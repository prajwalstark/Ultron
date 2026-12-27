import {
  ArchiveIcon,
  ArrowCounterClockwiseIcon,
  ChatCircleDotsIcon,
  FlagIcon,
  PauseIcon,
  PencilSimpleIcon,
  PlayIcon,
  PlusIcon,
  TrashIcon,
} from "@phosphor-icons/react";
import { Link, useNavigate } from "react-router";
import { useAct, useGet } from "../api/queries";
import type { AgentOut } from "../api/types";
import { count } from "../lib/format";
import { ButtonLink } from "../ui/button";
import { Confirm } from "../ui/dialog";
import { Flag, PresenceFlag, presenceOf } from "../ui/flag";
import { Menu } from "../ui/menu";
import { Empty, Loaded, Page, Rows } from "../ui/page";

export const LEVELS: Record<AgentOut["permission_level"], { label: string; text: string }> = {
  read_only: {
    label: "Read only",
    text: "Looks things up and answers. Cannot change anything, not even files in its workspace.",
  },
  assisted: {
    label: "Assisted",
    text: "Works freely in its own workspace. Asks before it changes, sends or deletes anything in your apps.",
  },
  autonomous: {
    label: "Autonomous",
    text: "Also changes data in your apps without asking. Still asks before it sends or deletes something.",
  },
};

export default function Teammates() {
  const agents = useGet("GET /agents", { query: { archived: true } });
  return (
    <Page
      title="Teammates"
      intro="Each teammate has its own instructions, model, memory and permissions."
      actions={
        <ButtonLink to="/teammates/new" look="primary" icon={PlusIcon}>
          Add teammate
        </ButtonLink>
      }
    >
      <Loaded query={agents}>
        {(all) => {
          const team = all.filter((a) => !a.archived_at);
          const archived = all.filter((a) => a.archived_at);
          return (
            <div className="grid gap-8">
              {team.length === 0 ? (
                <Empty
                  icon={FlagIcon}
                  title="Your team is empty"
                  action={
                    <ButtonLink to="/teammates/new" look="primary" icon={PlusIcon}>
                      Add teammate
                    </ButtonLink>
                  }
                >
                  Pick one of seven roles as a starting point, or describe your own.
                </Empty>
              ) : (
                <Rows>
                  {team.map((agent) => (
                    <TeammateRow key={agent.id} agent={agent} />
                  ))}
                </Rows>
              )}
              {archived.length > 0 && (
                <details>
                  <summary className="min-h-9 font-semibold">
                    {count(archived.length, "archived teammate")}
                  </summary>
                  <Rows className="mt-2">
                    {archived.map((agent) => (
                      <TeammateRow key={agent.id} agent={agent} />
                    ))}
                  </Rows>
                </details>
              )}
            </div>
          );
        }}
      </Loaded>
    </Page>
  );
}

function TeammateRow({ agent }: { agent: AgentOut }) {
  return (
    <li className="flex items-start gap-4 px-4 py-4 md:px-5">
      {agent.archived_at ? (
        <Flag avatar={agent.avatar} size={44} className="opacity-50" />
      ) : (
        <PresenceFlag agent={agent} size={44} />
      )}
      <div className="min-w-0 flex-1 md:grid md:grid-cols-[minmax(0,1fr)_minmax(0,14rem)] md:gap-6">
        <div className="min-w-0">
          <h2 className="text-base">
            <Link to={`/teammates/${agent.id}`} className="font-semibold hover:underline">
              {agent.name}
            </Link>
            {agent.role && (
              <span className="font-normal text-muted">, {agent.role.toLowerCase()}</span>
            )}
          </h2>
          <p className="line-clamp-2 max-w-[60ch] text-muted">{agent.description}</p>
        </div>
        <p className="mt-1 text-sm text-muted md:mt-0.5">
          <span className="block text-ink">
            {agent.archived_at ? "Archived" : agent.current_task || presenceOf(agent)}
          </span>
          <span className="block">{LEVELS[agent.permission_level].label}</span>
          <span className="block">
            {agent.completed_tasks + agent.failed_tasks === 0
              ? "No finished tasks yet"
              : `${count(agent.completed_tasks, "task")} completed${agent.failed_tasks ? `, ${agent.failed_tasks} failed` : ""}`}
          </span>
        </p>
      </div>
      {!agent.archived_at && (
        <Link
          to={`/chat?with=${agent.id}`}
          aria-label={`Chat with ${agent.name}`}
          className="grid size-11 shrink-0 place-items-center rounded-control text-muted hover:bg-hover hover:text-ink md:size-9"
        >
          <ChatCircleDotsIcon size={20} aria-hidden="true" />
        </Link>
      )}
      <AgentMenu agent={agent} />
    </li>
  );
}

const FRESH = ["GET /agents", "GET /agents/{agent_id}", "GET /overview"] as const;

export function AgentMenu({ agent }: { agent: AgentOut }) {
  const path = { agent_id: agent.id };
  const navigate = useNavigate();
  const change = useAct("PATCH /agents/{agent_id}", { refresh: [...FRESH] });
  const remove = useAct("DELETE /agents/{agent_id}", {
    done: `${agent.name} was deleted`,
    refresh: ["GET /agents", "GET /overview"],
    onSuccess: () => void navigate("/teammates"),
  });
  return (
    <Confirm
      title={`Delete ${agent.name}?`}
      text={`${agent.name}'s instructions, permissions and memory are deleted, and running work stops. Finished tasks and messages stay. This cannot be undone.`}
      action={`Delete ${agent.name}`}
      onConfirm={() => remove.mutateAsync({ path })}
    >
      {(open) => (
        <Menu
          label={`Options for ${agent.name}`}
          items={
            agent.archived_at
              ? [
                  {
                    label: "Bring back",
                    icon: ArrowCounterClockwiseIcon,
                    onSelect: () => change.mutate({ path, body: { archived: false } }),
                  },
                  { label: "Delete", icon: TrashIcon, danger: true, onSelect: open },
                ]
              : [
                  {
                    label: "Edit",
                    icon: PencilSimpleIcon,
                    onSelect: () => void navigate(`/teammates/${agent.id}`),
                  },
                  {
                    label: agent.paused ? "Resume work" : "Pause",
                    icon: agent.paused ? PlayIcon : PauseIcon,
                    onSelect: () => change.mutate({ path, body: { paused: !agent.paused } }),
                  },
                  {
                    label: "Archive",
                    icon: ArchiveIcon,
                    onSelect: () => change.mutate({ path, body: { archived: true } }),
                  },
                  { label: "Delete", icon: TrashIcon, danger: true, onSelect: open },
                ]
          }
        />
      )}
    </Confirm>
  );
}
