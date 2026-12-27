"""Conversations: who answers a message, and keeping long ones within the context window."""

from __future__ import annotations

import logging
import re

from sqlalchemy import select, update

from ..llm.base import ChatOptions, LLMError, LLMMessage
from ..models import Agent, Attachment, Conversation, Message, Task
from ..services import Services, Tx
from .prompt import estimate_tokens
from .tasks import TaskStateError, create_task, title_from

logger = logging.getLogger(__name__)

MENTION = re.compile(r"(?<![\w@./])@([A-Za-z0-9][\w-]*)")
KEEP_RECENT = 8


async def post_message(
    tx: Tx, conversation: Conversation, content: str, attachment_ids: list[str]
) -> tuple[Message, list[Task]]:
    """Save a user message and queue one reply per addressed teammate."""
    user_id = conversation.user_id
    agents = {
        a.id: a
        for a in await tx.session.scalars(
            select(Agent).where(Agent.user_id == user_id, Agent.archived_at.is_(None))
        )
    }
    members = [agents[i] for i in conversation.agent_ids if i in agents]
    by_handle = {a.handle.casefold(): a for a in agents.values()}
    mentioned: list[Agent] = []
    for handle in MENTION.findall(content):
        if handle.casefold() in ("all", "everyone"):
            mentioned += [a for a in members if a not in mentioned]
        elif (agent := by_handle.get(handle.casefold())) and agent not in mentioned:
            mentioned.append(agent)
    responders = mentioned or members[:1]
    if not responders:
        raise TaskStateError("The teammates in this conversation no longer exist. Start a new one.")
    for agent in responders:
        if agent.id not in conversation.agent_ids:
            conversation.agent_ids = [*conversation.agent_ids, agent.id]
            conversation.kind = "group"

    message = Message(conversation_id=conversation.id, role="user", content=content)
    tx.session.add(message)
    await tx.session.flush()
    if attachment_ids:
        await tx.session.execute(
            update(Attachment)
            .where(
                Attachment.id.in_(attachment_ids),
                Attachment.user_id == user_id,
                Attachment.message_id.is_(None),
                Attachment.task_id.is_(None),
            )
            .values(message_id=message.id)
        )
    if not conversation.title:
        conversation.title = title_from(content or "New conversation")
    conversation.updated_at = message.created_at

    tasks = []
    for agent in responders:
        task = await create_task(
            tx,
            user_id=user_id,
            agent=agent,
            description=content,
            kind="chat",
            conversation_id=conversation.id,
            project_id=conversation.project_id,
            priority=10,
        )
        tx.session.add(
            Message(
                conversation_id=conversation.id,
                role="agent",
                agent_id=agent.id,
                task_id=task.id,
                status="queued",
            )
        )
        await tx.session.flush()
        tasks.append(task)
    tx.live(user_id, "message", conversation_id=conversation.id, message_id=message.id)
    return message, tasks


async def summarize_if_long(services: Services, conversation_id: str, task: Task) -> None:
    """Fold older turns into a summary once they would crowd out the context window."""
    async with services.db.read() as session:
        conversation = await session.get(Conversation, conversation_id)
        agent = await session.get(Agent, task.agent_id) if task.agent_id else None
        if conversation is None or agent is None:
            return
        rows = list(
            await session.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation_id,
                    Message.seq > conversation.summary_seq,
                )
                .order_by(Message.seq)
            )
        )
        names = {
            a.id: a.name
            for a in await session.scalars(select(Agent).where(Agent.user_id == agent.user_id))
        }
    if len(rows) <= KEEP_RECENT + 2:
        return
    if sum(estimate_tokens(m.content) for m in rows) < agent.context_tokens // 3:
        return
    old = rows[:-KEEP_RECENT]
    if any(m.status in ("queued", "working", "waiting") for m in old):
        return
    from ..models import ModelProvider

    async with services.db.read() as session:
        query = select(ModelProvider).where(ModelProvider.user_id == agent.user_id)
        if agent.provider_id:
            query = query.where(ModelProvider.id == agent.provider_id)
        provider = await session.scalar(query.order_by(ModelProvider.is_default.desc()).limit(1))
    model = agent.model or (provider.default_model if provider else "")
    if provider is None or not model:
        return
    room = agent.context_tokens * 3 // 2
    lines = "\n".join(
        f"{names.get(m.agent_id or '', 'Teammate') if m.role == 'agent' else 'User'}: {m.content[:1500]}"
        for m in old
    )[-room:]
    prompt = (
        "Summarize this conversation for later reference in at most 200 words. Keep decisions, facts, "
        "names, numbers and open requests. Leave out greetings. Write only the summary.\n\n"
        + (f"Summary so far:\n{conversation.summary}\n\n" if conversation.summary else "")
        + f"Conversation:\n{lines}"
    )
    handle = services.llm.get(provider)
    try:
        async with handle.slots:
            result = await handle.client.chat(
                model, [LLMMessage("user", prompt)], [], ChatOptions(0.2, agent.context_tokens, 600)
            )
    except LLMError as exc:
        logger.warning("could not summarize a conversation", extra={"error": str(exc)})
        return
    if result.text.strip():
        async with services.db.write() as session:
            await session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.summary_seq == conversation.summary_seq,
                )
                .values(summary=result.text.strip()[:4000], summary_seq=old[-1].seq)
            )
