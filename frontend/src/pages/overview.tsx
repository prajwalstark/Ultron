import { ChatCircleDotsIcon, CheckCircleIcon } from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { useGet } from "../api/queries";
import type { AgentOut, Overview as Data } from "../api/types";
import { cx } from "../lib/cx";
import { count, dateTime, describeTrigger, list } from "../lib/format";
import { useAgents, useMe } from "../lib/hooks";
import { ApprovalCard } from "../ui/approval";
import { ButtonLink } from "../ui/button";
import { EventRows } from "../ui/event-list";
import { Flag, presenceOf } from "../ui/flag";
import { Loaded, Page, Panel, Rows, Section, TextLink } from "../ui/page";
import { ConnectionMark } from "../ui/status";
import { TaskRow } from "../ui/task-row";
import { useNewTask } from "./new-task";

function greeting(name: string, hour = new Date().getHours()): string {
  const part =
    hour < 5
      ? "Good night"
      : hour < 12
        ? "Good morning"
        : hour < 18
          ? "Good afternoon"
          : "Good evening";
  return `${part}, ${name.split(" ")[0]}`;
}

export default function Overview() {
  const me = useMe();
  const overview = useGet("GET /overview", undefined, { every: 60_000 });
  return (
    <Page
      title="Overview"
      heading={greeting(me.name)}
      intro={overview.data && <Summary data={overview.data} />}
    >
      <Loaded query={overview}>{(data) => <Board data={data} />}</Loaded>
    </Page>
  );
}

/** The state of things in one or two sentences, instead of a row of numbers. */
export function Summary({ data }: { data: Data }) {
  const waiting = data.approvals.length + data.attention.length;
  const working = data.agents.filter((a) => a.status === "working").map((a) => a.name);
  const week = data.completed_week + data.failed_week;
  return (
    <span className="text-lg text-ink">
      {waiting > 0 && (
        <>
          <TextLink to="/approvals">
            {waiting === 1 ? "One thing needs" : `${count(waiting, "thing")} need`} you
          </TextLink>
          .{" "}
        </>
      )}
      {working.length > 0
        ? `${list(working)} ${working.length === 1 ? "is" : "are"} working.`
        : waiting === 0 && "Nobody is working and nothing is waiting."}{" "}
      {week > 0 &&
        `In the last seven days, ${count(data.completed_week, "task")} ${data.completed_week === 1 ? "was" : "were"} completed${
          data.failed_week > 0 ? ` and ${data.failed_week} failed` : ""
        }.`}
    </span>
  );
}

function Board({ data }: { data: Data }) {
  const { byId } = useAgents();
  const { setup } = data;
  const ready = setup.has_model && setup.has_teammate && setup.has_conversation;
  const active = data.active_tasks.filter((t) => t.status !== "waiting_approval");
  return (
    <div className="grid grid-cols-1 gap-9 xl:grid-cols-[minmax(0,1fr)_21rem] xl:gap-10">
      <div className="grid min-w-0 grid-cols-1 content-start gap-9">
        {!ready && <FirstSteps setup={setup} />}
        {(data.approvals.length > 0 || data.attention.length > 0) && (
          <Section title="Needs you" aside={<TextLink to="/approvals">Open all</TextLink>}>
            <div className="grid gap-4">
              {data.approvals.slice(0, 3).map((approval) => (
                <ApprovalCard key={approval.id} approval={approval} />
              ))}
              {data.attention.length > 0 && (
                <Rows>
                  {data.attention.map((task) => (
                    <TaskRow key={task.id} task={task} agent={byId.get(task.agent_id ?? "")} />
                  ))}
                </Rows>
              )}
            </div>
          </Section>
        )}
        <Section title="Working now" aside={<TextLink to="/tasks">All tasks</TextLink>}>
          {active.length > 0 ? (
            <Rows>
              {active.map((task) => (
                <TaskRow key={task.id} task={task} agent={byId.get(task.agent_id ?? "")} />
              ))}
            </Rows>
          ) : (
            <Quiet>
              No task is running.{" "}
              {setup.has_teammate && (
                <button
                  type="button"
                  className="font-medium text-accent underline underline-offset-2 hover:no-underline"
                  onClick={() => useNewTask.getState().show()}
                >
                  Give someone a task
                </button>
              )}
            </Quiet>
          )}
        </Section>
        <Section title="Latest activity" aside={<TextLink to="/activity">All activity</TextLink>}>
          {data.events.length > 0 ? (
            <EventRows events={data.events} byId={byId} />
          ) : (
            <Quiet>What you and your teammates do is recorded here.</Quiet>
          )}
        </Section>
      </div>
      <div className="grid min-w-0 grid-cols-1 content-start gap-9 md:grid-cols-2 xl:grid-cols-1">
        {data.agents.length > 0 && (
          <Section title="Team" aside={<TextLink to="/teammates">Manage</TextLink>}>
            <Team agents={data.agents} />
          </Section>
        )}
        <Section title="Coming up" aside={<TextLink to="/automations">Automations</TextLink>}>
          {data.upcoming.length > 0 ? (
            <Rows>
              {data.upcoming.map((automation) => (
                <li key={automation.id} className="px-4 py-2.5">
                  <Link
                    to={`/automations/${automation.id}`}
                    className="font-semibold hover:underline"
                  >
                    {automation.name}
                  </Link>
                  <p className="text-sm text-muted">
                    {automation.next_run_at
                      ? dateTime(automation.next_run_at)
                      : describeTrigger(automation)}
                  </p>
                </li>
              ))}
            </Rows>
          ) : (
            <Quiet>
              Nothing is scheduled. <TextLink to="/automations/new">Add an automation</TextLink>
            </Quiet>
          )}
        </Section>
        <Section
          title="Connected apps"
          aside={<TextLink to="/integrations">Integrations</TextLink>}
        >
          {data.apps.length > 0 || data.mcp_servers > 0 ? (
            <Rows>
              {data.apps.map((app) => (
                <li key={app.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                  <span className="min-w-0">
                    <Link
                      to={`/integrations/${app.provider}`}
                      className="block truncate font-semibold hover:underline"
                    >
                      {app.name}
                    </Link>
                    <span className="block truncate text-sm text-muted">{app.account}</span>
                  </span>
                  <ConnectionMark status={app.status} />
                </li>
              ))}
              {data.mcp_servers > 0 && (
                <li className="px-4 py-2.5">
                  <Link to="/mcp" className="font-semibold hover:underline">
                    {count(data.mcp_servers, "MCP server")}
                  </Link>
                </li>
              )}
            </Rows>
          ) : (
            <Quiet>
              Teammates can use your email, calendar, code and chat once you{" "}
              <TextLink to="/integrations">connect an app</TextLink>.
            </Quiet>
          )}
        </Section>
      </div>
    </div>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="border-t pt-3 text-muted">{children}</p>;
}

function Team({ agents }: { agents: AgentOut[] }) {
  return (
    <Rows>
      {agents.map((agent) => (
        <li key={agent.id} className="flex items-center gap-3 px-4 py-2.5">
          <Flag avatar={agent.avatar} size={30} className={cx(agent.paused && "opacity-50")} />
          <div className="min-w-0 flex-1">
            <Link
              to={`/teammates/${agent.id}`}
              className="block truncate font-semibold hover:underline"
            >
              {agent.name}
            </Link>
            <span className="block truncate text-sm text-muted">
              {agent.current_task || presenceOf(agent)}
            </span>
          </div>
          <Link
            to={`/chat?with=${agent.id}`}
            aria-label={`Chat with ${agent.name}`}
            className="grid size-11 place-items-center rounded-control text-muted hover:bg-hover hover:text-ink md:size-9"
          >
            <ChatCircleDotsIcon size={20} aria-hidden="true" />
          </Link>
        </li>
      ))}
    </Rows>
  );
}

function FirstSteps({ setup }: { setup: Data["setup"] }) {
  const steps = [
    {
      done: setup.has_model,
      title: "Connect a model",
      text: "Use Ollama on this machine, or any server that speaks the OpenAI format. No account is needed.",
      to: "/settings/models",
      action: "Choose a model",
    },
    {
      done: setup.has_teammate,
      title: "Add a teammate",
      text: "Start from a role such as research or email, or write your own.",
      to: "/teammates/new",
      action: "Add a teammate",
    },
    {
      done: setup.has_conversation,
      title: "Say hello",
      text: "Ask a question, or hand over a first small task.",
      to: "/chat",
      action: "Open chat",
    },
  ];
  const next = steps.findIndex((s) => !s.done);
  return (
    <Panel>
      <h2 className="text-lg">Get your first teammate working</h2>
      <ol className="mt-4 grid gap-4">
        {steps.map((step, i) => (
          <li key={step.title} className="flex gap-3.5">
            {step.done ? (
              <CheckCircleIcon
                size={28}
                weight="fill"
                className="shrink-0 text-ok"
                aria-label="Done"
                role="img"
              />
            ) : (
              <span
                className={cx(
                  "grid size-7 shrink-0 place-items-center rounded-full border-2 text-sm font-bold",
                  i === next ? "border-ink" : "border-control text-muted",
                )}
              >
                {i + 1}
              </span>
            )}
            <div className="min-w-0 flex-1">
              <h3 className={cx("leading-7", step.done && "font-normal text-muted")}>
                {step.title}
              </h3>
              {!step.done && <p className="text-muted">{step.text}</p>}
              {i === next && (
                <ButtonLink to={step.to} look="primary" className="mt-2.5">
                  {step.action}
                </ButtonLink>
              )}
            </div>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
