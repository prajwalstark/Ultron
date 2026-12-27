import {
  ArchiveIcon,
  ArrowDownIcon,
  CaretLeftIcon,
  ChatCircleDotsIcon,
  FolderIcon,
  MagnifyingGlassIcon,
  PencilSimpleIcon,
  PlusIcon,
  TrashIcon,
  UserPlusIcon,
} from "@phosphor-icons/react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, useNavigate, useParams, useSearchParams } from "react-router";
import { call } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { AgentOut, ConversationOut, MessageOut } from "../api/types";
import { cx } from "../lib/cx";
import { list } from "../lib/format";
import { useAgents, useMedia, useSettled, useTitle } from "../lib/hooks";
import { useLive } from "../lib/live";
import { Button, ButtonLink } from "../ui/button";
import { Confirm, Dialog } from "../ui/dialog";
import { SelectField, TextField } from "../ui/field";
import { Flag, PresenceFlag, presenceOf } from "../ui/flag";
import { Menu } from "../ui/menu";
import { Empty, Failed, Loading, Time } from "../ui/page";
import { Composer } from "./chat-composer";
import { MessageView } from "./chat-message";

export default function Chat() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const wide = useMedia("(min-width: 64rem)");
  const composing = params.has("with") || params.has("new");
  return (
    <div className="flex h-[calc(100dvh-7rem-env(safe-area-inset-bottom))] in-[.thread]:h-dvh lg:h-dvh">
      {(wide || (!id && !composing)) && <Conversations currentId={id} />}
      {id ? (
        <Thread key={id} id={id} />
      ) : (
        (wide || composing) && (
          <NewConversation key={params.get("with") ?? ""} agentId={params.get("with")} />
        )
      )}
    </div>
  );
}

function nameOf(conversation: ConversationOut, byId: Map<string, AgentOut>): string {
  if (conversation.title) return conversation.title;
  return list(conversation.agent_ids.map((a) => byId.get(a)?.name ?? "Former teammate"));
}

function Conversations({ currentId }: { currentId: string | undefined }) {
  const [search, setSearch] = useState("");
  const [archived, setArchived] = useState(false);
  const q = useSettled(search.trim());
  const found = useGet("GET /conversations", { query: { q, archived } }, { keep: true });
  const { byId } = useAgents();
  useTitle("Chat");
  return (
    <section
      aria-label="Conversations"
      className="flex min-w-0 flex-1 flex-col border-r bg-surface lg:w-80 lg:flex-none"
    >
      <header className="grid gap-2 border-b px-4 pt-4 pb-3 lg:pt-5">
        <div className="flex items-center justify-between">
          <h1 className="text-2xl lg:text-xl">{archived ? "Archived chats" : "Chat"}</h1>
          <ButtonLink to="/chat?new" small icon={PlusIcon}>
            New chat
          </ButtonLink>
        </div>
        <label className="relative">
          <span className="sr-only">Search chats</span>
          <MagnifyingGlassIcon
            size={18}
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
          />
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search titles and messages"
            className="h-11 w-full rounded-control border border-control bg-surface pr-3 pl-9 placeholder:text-muted lg:h-9"
          />
        </label>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {found.data ? (
          found.data.length === 0 ? (
            <p className="p-4 text-muted">
              {q
                ? "No chat matches your search."
                : archived
                  ? "Nothing is archived."
                  : "Your conversations appear here."}
            </p>
          ) : (
            <ul className="grid gap-0.5 p-2">
              {found.data.map((conversation) => (
                <Row
                  key={conversation.id}
                  conversation={conversation}
                  current={conversation.id === currentId}
                  byId={byId}
                />
              ))}
            </ul>
          )
        ) : found.error ? (
          <div className="p-4">
            <Failed error={found.error} retry={found.refetch} />
          </div>
        ) : (
          <div className="p-4">
            <Loading />
          </div>
        )}
      </div>
      <button
        type="button"
        className="flex min-h-11 items-center gap-2 border-t px-4 text-sm text-muted hover:bg-hover hover:text-ink"
        onClick={() => setArchived(!archived)}
      >
        <ArchiveIcon size={18} aria-hidden="true" />
        {archived ? "Back to current chats" : "Archived chats"}
      </button>
    </section>
  );
}

function Row({
  conversation,
  current,
  byId,
}: {
  conversation: ConversationOut;
  current: boolean;
  byId: Map<string, AgentOut>;
}) {
  const members = conversation.agent_ids.flatMap((a) => byId.get(a) ?? []);
  return (
    <li>
      <NavLink
        to={`/chat/${conversation.id}`}
        className={cx(
          "flex items-start gap-3 rounded-control px-2.5 py-2.5",
          current ? "bg-accent-soft" : "hover:bg-hover",
        )}
      >
        <Flags agents={members} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline justify-between gap-2">
            <span className="truncate font-semibold">{nameOf(conversation, byId)}</span>
            <Time at={conversation.updated_at} className="shrink-0 text-xs text-muted" />
          </span>
          <span className="flex items-center gap-2 text-sm text-muted">
            {conversation.waiting ? (
              <span className="rounded-control bg-signal px-1.5 text-xs font-semibold text-on-signal">
                Needs you
              </span>
            ) : conversation.busy ? (
              <span className="text-accent">Working</span>
            ) : (
              <span className="truncate">{conversation.last_message || "No messages yet"}</span>
            )}
          </span>
        </span>
      </NavLink>
    </li>
  );
}

/** One flag, or two overlapping ones for a group. */
function Flags({ agents }: { agents: AgentOut[] }) {
  const [first, second] = agents;
  if (!first) return <span className="mt-0.5 size-7 shrink-0 rounded-flag border border-dashed" />;
  if (!second) return <Flag avatar={first.avatar} size={28} className="mt-0.5" />;
  return (
    <span className="relative mt-0.5 size-7 shrink-0">
      <Flag avatar={first.avatar} size={20} className="absolute top-0 left-0" />
      <Flag avatar={second.avatar} size={20} className="absolute right-0 bottom-0" />
    </span>
  );
}

function NewConversation({ agentId }: { agentId: string | null }) {
  useTitle("New chat");
  const { agents, loading } = useAgents();
  const existing = useGet("GET /conversations", { query: { q: "", archived: false } });
  const [chosen, setChosen] = useState<string[]>(agentId ? [agentId] : []);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const [params] = useSearchParams();

  // "Chat with Ada" opens the conversation that is already going on.
  const latest =
    agentId && !params.has("new")
      ? existing.data?.find((c) => c.agent_ids.length === 1 && c.agent_ids[0] === agentId)
      : undefined;
  useEffect(() => {
    if (latest) void navigate(`/chat/${latest.id}`, { replace: true });
  }, [latest, navigate]);

  if (loading || latest || (agentId && existing.isPending)) return null;
  if (agents.length === 0)
    return (
      <div className="flex-1 p-4 md:p-8">
        <Empty
          icon={ChatCircleDotsIcon}
          title="You have no teammates yet"
          action={
            <ButtonLink look="primary" to="/teammates/new">
              Add a teammate
            </ButtonLink>
          }
        >
          Add your first teammate, then come back here to talk to them.
        </Empty>
      </div>
    );
  const members = chosen.flatMap((c) => agents.find((a) => a.id === c) ?? []);
  const send = async (content: string, attachmentIds: string[]) => {
    setBusy(true);
    setError("");
    try {
      const conversation = await call("POST /conversations", { body: { agent_ids: chosen } });
      await call("POST /conversations/{conversation_id}/messages", {
        path: { conversation_id: conversation.id },
        body: { content, attachment_ids: attachmentIds },
      });
      void navigate(`/chat/${conversation.id}`, { replace: true });
      return true;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The message was not sent.");
      return false;
    } finally {
      setBusy(false);
    }
  };
  return (
    <section aria-label="New chat" className="flex min-w-0 flex-1 flex-col bg-surface">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto grid max-w-3xl gap-5 px-4 py-6 md:px-8 md:py-10">
          <div>
            <h1 className="text-2xl">Who should join?</h1>
            <p className="mt-1 text-muted">
              Pick one teammate, or several for a group. In a group, mention someone with @ to
              decide who answers.
            </p>
          </div>
          <ul className="grid gap-2 sm:grid-cols-2">
            {agents.map((agent) => (
              <li key={agent.id}>
                <label
                  className={cx(
                    "flex h-full cursor-pointer items-center gap-3 rounded-panel border px-3.5 py-3 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent",
                    chosen.includes(agent.id) ? "border-accent bg-accent-soft" : "hover:bg-hover",
                  )}
                >
                  <input
                    type="checkbox"
                    className="size-4.5 accent-(--accent) outline-none"
                    checked={chosen.includes(agent.id)}
                    onChange={(event) =>
                      setChosen(
                        event.target.checked
                          ? [...chosen, agent.id]
                          : chosen.filter((c) => c !== agent.id),
                      )
                    }
                  />
                  <PresenceFlag agent={agent} size={28} />
                  <span className="min-w-0">
                    <span className="block truncate font-semibold">{agent.name}</span>
                    <span className="block truncate text-sm text-muted">
                      {agent.role || presenceOf(agent)}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </div>
      </div>
      <Composer
        draftKey="new"
        members={members}
        busy={busy}
        error={error}
        disabledText={members.length === 0 ? "Pick a teammate first" : ""}
        onSend={send}
      />
    </section>
  );
}

const PAGE = 40;

function Thread({ id }: { id: string }) {
  const path = { conversation_id: id };
  const conversation = useGet("GET /conversations/{conversation_id}", { path });
  const messages = useInfiniteQuery({
    queryKey: ["GET messages", id],
    queryFn: ({ pageParam, signal }) =>
      call("GET /conversations/{conversation_id}/messages", {
        path,
        query: { limit: PAGE, ...(pageParam ? { before: pageParam } : {}) },
        signal,
      }),
    initialPageParam: 0,
    getNextPageParam: (page) => (page.has_more ? page.messages[0]?.seq : undefined),
  });
  const { byId } = useAgents();
  const send = useAct("POST /conversations/{conversation_id}/messages", {
    quiet: true,
    refresh: ["GET /conversations"],
    onSuccess: () => void messages.refetch(),
  });
  const all = useMemo(
    () => (messages.data ? [...messages.data.pages].reverse().flatMap((p) => p.messages) : []),
    [messages.data],
  );
  const members = (conversation.data?.agent_ids ?? []).flatMap((a) => byId.get(a) ?? []);
  const title = conversation.data ? nameOf(conversation.data, byId) : "Chat";
  useTitle(title);
  if (conversation.error && !conversation.data)
    return (
      <div className="flex-1 p-4 md:p-8">
        <Failed error={conversation.error} retry={conversation.refetch} />
      </div>
    );
  return (
    <section aria-label={title} className="flex min-w-0 flex-1 flex-col bg-surface">
      <header className="flex items-center gap-3 border-b px-2 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] lg:px-6">
        <Link
          to="/chat"
          aria-label="All chats"
          className="grid size-11 place-items-center rounded-control text-muted hover:bg-hover lg:hidden"
        >
          <CaretLeftIcon size={20} aria-hidden="true" />
        </Link>
        <Flags agents={members} />
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-base font-semibold">{title}</h1>
          <p className="truncate text-sm text-muted">
            {members.length === 1 && members[0]
              ? members[0].role
                ? `${members[0].name}, ${members[0].role.toLowerCase()}`
                : members[0].name
              : list(members.map((m) => m.name))}
          </p>
        </div>
        {conversation.data && <ThreadMenu conversation={conversation.data} />}
      </header>
      <Log
        messages={all}
        byId={byId}
        loading={messages.isPending}
        error={messages.error}
        retry={messages.refetch}
        older={messages.hasNextPage ? messages.fetchNextPage : undefined}
        loadingOlder={messages.isFetchingNextPage}
      />
      <Composer
        draftKey={id}
        members={members}
        busy={send.isPending}
        error={send.error?.message ?? ""}
        onSend={async (content, attachmentIds) => {
          try {
            await send.mutateAsync({ path, body: { content, attachment_ids: attachmentIds } });
            return true;
          } catch {
            return false; // shown above the field
          }
        }}
      />
    </section>
  );
}

interface LogProps {
  messages: MessageOut[];
  byId: Map<string, AgentOut>;
  loading: boolean;
  error: unknown;
  retry: () => unknown;
  older: (() => unknown) | undefined;
  loadingOlder: boolean;
}

/** The messages. Follows new text while the reader is at the end, and stays put otherwise. */
function Log({ messages, byId, loading, error, retry, older, loadingOlder }: LogProps) {
  const box = useRef<HTMLDivElement>(null);
  const [atEnd, setAtEnd] = useState(true);
  const following = useRef(true);
  const heightBefore = useRef(0);
  const drafts = useLive((state) => state.drafts);
  const oldest = messages[0]?.id;
  const oldestSeen = useRef(oldest);

  const toEnd = useCallback(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, []);

  // Older messages appear above the reader's position, which has to stay where it is.
  // biome-ignore lint/correctness/useExhaustiveDependencies: these are what changes the height
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    if (following.current) toEnd();
    else if (oldestSeen.current !== oldest) el.scrollTop += el.scrollHeight - heightBefore.current;
    oldestSeen.current = oldest;
    heightBefore.current = el.scrollHeight;
  }, [messages, drafts, oldest, toEnd]);

  return (
    <div className="relative min-h-0 flex-1">
      <Spoken messages={messages} byId={byId} />
      <div
        ref={box}
        role="log"
        aria-label="Messages"
        onScroll={(event) => {
          const el = event.currentTarget;
          const end = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
          following.current = end;
          setAtEnd(end);
        }}
        className="h-full overflow-y-auto overscroll-contain"
      >
        <div className="mx-auto grid max-w-3xl gap-6 px-4 py-6 md:px-8">
          {older && (
            <div className="text-center">
              <Button small busy={loadingOlder} onClick={() => void older()}>
                Show older messages
              </Button>
            </div>
          )}
          {messages.length === 0 && Boolean(error) && <Failed error={error} retry={retry} />}
          {messages.length === 0 && loading && <Loading rows={3} />}
          {messages.length === 0 && !loading && !error && (
            <p className="text-muted">No messages yet. Write the first one below.</p>
          )}
          <ol className="grid gap-6">
            {messages.map((message) => (
              <MessageView
                key={message.id}
                message={message}
                agent={byId.get(message.agent_id ?? "")}
              />
            ))}
          </ol>
        </div>
      </div>
      {!atEnd && messages.length > 0 && (
        <div className="absolute inset-x-0 bottom-3 grid place-items-center">
          <Button
            small
            icon={ArrowDownIcon}
            className="shadow-float"
            onClick={() => {
              following.current = true;
              toEnd();
            }}
          >
            Newest messages
          </Button>
        </div>
      )}
    </div>
  );
}

function ThreadMenu({ conversation }: { conversation: ConversationOut }) {
  const [dialog, setDialog] = useState<"rename" | "people" | "project" | null>(null);
  const navigate = useNavigate();
  const path = { conversation_id: conversation.id };
  const archive = useAct("PATCH /conversations/{conversation_id}", {
    done: conversation.archived_at ? "Moved back to your chats" : "Archived",
    refresh: ["GET /conversations", "GET /conversations/{conversation_id}"],
    onSuccess: (answer) => {
      if (answer.archived_at) void navigate("/chat");
    },
  });
  const remove = useAct("DELETE /conversations/{conversation_id}", {
    done: "Chat deleted",
    refresh: ["GET /conversations"],
    onSuccess: () => void navigate("/chat", { replace: true }),
  });
  return (
    <>
      <Confirm
        title="Delete this chat?"
        text="All messages and files in it are deleted. This cannot be undone."
        action="Delete chat"
        onConfirm={() => remove.mutateAsync({ path })}
      >
        {(open) => (
          <Menu
            label="Chat options"
            items={[
              { label: "Rename", icon: PencilSimpleIcon, onSelect: () => setDialog("rename") },
              { label: "Teammates", icon: UserPlusIcon, onSelect: () => setDialog("people") },
              { label: "Project", icon: FolderIcon, onSelect: () => setDialog("project") },
              {
                label: conversation.archived_at ? "Move back" : "Archive",
                icon: ArchiveIcon,
                onSelect: () =>
                  archive.mutate({ path, body: { archived: !conversation.archived_at } }),
              },
              { label: "Delete", icon: TrashIcon, danger: true, onSelect: open },
            ]}
          />
        )}
      </Confirm>
      {dialog === "rename" && (
        <RenameDialog conversation={conversation} onClose={() => setDialog(null)} />
      )}
      {dialog === "people" && (
        <PeopleDialog conversation={conversation} onClose={() => setDialog(null)} />
      )}
      {dialog === "project" && (
        <ProjectDialog conversation={conversation} onClose={() => setDialog(null)} />
      )}
    </>
  );
}

interface DialogProps {
  conversation: ConversationOut;
  onClose: () => void;
}

function useChange(onClose: () => void) {
  return useAct("PATCH /conversations/{conversation_id}", {
    done: "Saved",
    refresh: ["GET /conversations", "GET /conversations/{conversation_id}"],
    onSuccess: onClose,
  });
}

function RenameDialog({ conversation, onClose }: DialogProps) {
  const [title, setTitle] = useState(conversation.title);
  const change = useChange(onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title="Rename chat"
      onSubmit={() =>
        change.mutate({ path: { conversation_id: conversation.id }, body: { title: title.trim() } })
      }
      footer={
        <Button look="primary" type="submit" busy={change.isPending} disabled={!title.trim()}>
          Save name
        </Button>
      }
    >
      <TextField
        label="Name"
        autoFocus
        maxLength={200}
        value={title}
        onChange={(event) => setTitle(event.target.value)}
      />
    </Dialog>
  );
}

function PeopleDialog({ conversation, onClose }: DialogProps) {
  const { agents } = useAgents();
  const [chosen, setChosen] = useState(
    conversation.agent_ids.filter((id) => agents.some((a) => a.id === id)),
  );
  const change = useChange(onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title="Teammates in this chat"
      description="The first one answers when you mention nobody."
      onSubmit={() =>
        change.mutate({ path: { conversation_id: conversation.id }, body: { agent_ids: chosen } })
      }
      footer={
        <Button look="primary" type="submit" busy={change.isPending} disabled={chosen.length === 0}>
          Save teammates
        </Button>
      }
    >
      <ul className="grid gap-1">
        {agents.map((agent) => (
          <li key={agent.id}>
            <label className="flex min-h-11 cursor-pointer items-center gap-3 rounded-control px-2 hover:bg-hover">
              <input
                type="checkbox"
                className="size-5 accent-(--accent)"
                checked={chosen.includes(agent.id)}
                onChange={(event) =>
                  setChosen(
                    event.target.checked
                      ? [...chosen, agent.id]
                      : chosen.filter((c) => c !== agent.id),
                  )
                }
              />
              <Flag avatar={agent.avatar} size={24} />
              <span className="flex-1">{agent.name}</span>
              {chosen[0] === agent.id && <span className="text-sm text-muted">Answers first</span>}
            </label>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}

function ProjectDialog({ conversation, onClose }: DialogProps) {
  const projects = useGet("GET /projects");
  const [projectId, setProjectId] = useState(conversation.project_id ?? "");
  const change = useChange(onClose);
  return (
    <Dialog
      open
      onClose={onClose}
      title="Project for this chat"
      description="Teammates then know the project's notes and can work on its code."
      onSubmit={() =>
        change.mutate({
          path: { conversation_id: conversation.id },
          body: { project_id: projectId || null },
        })
      }
      footer={
        <Button look="primary" type="submit" busy={change.isPending}>
          Save project
        </Button>
      }
    >
      <SelectField
        label="Project"
        value={projectId}
        onChange={(event) => setProjectId(event.target.value)}
        hint={
          projects.data?.length === 0
            ? "You have no projects yet. Add one under Settings, Projects."
            : undefined
        }
      >
        <option value="">None</option>
        {projects.data?.map((project) => (
          <option key={project.id} value={project.id}>
            {project.name}
          </option>
        ))}
      </SelectField>
    </Dialog>
  );
}

/** Text that grows word by word is not read out. A screen reader hears when it is complete. */
function Spoken({ messages, byId }: { messages: MessageOut[]; byId: Map<string, AgentOut> }) {
  const last = messages.findLast((message) => message.role !== "user");
  const [seen, setSeen] = useState("");
  const active = last?.status === "queued" || last?.status === "working";
  if (last && active && seen !== last.id) setSeen(last.id);
  const name = byId.get(last?.agent_id ?? "")?.name ?? "The teammate";
  return (
    <p role="status" className="sr-only">
      {last && !active && seen === last.id
        ? last.status === "waiting"
          ? `${name} needs you.`
          : `${name} has answered.`
        : ""}
    </p>
  );
}
