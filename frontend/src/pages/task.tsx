import {
  ArrowClockwiseIcon,
  CheckCircleIcon,
  CheckIcon,
  CircleDashedIcon,
  CircleNotchIcon,
  DownloadSimpleIcon,
  MinusCircleIcon,
  PlayIcon,
  StopIcon,
  TrashIcon,
  WarningIcon,
  XCircleIcon,
} from "@phosphor-icons/react";
import { type ReactNode, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { urlOf } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { PlanStepOut, Receipt, TaskDetail, TimelineItem } from "../api/types";
import { cx } from "../lib/cx";
import { clock, count, duration, size } from "../lib/format";
import { useAgents } from "../lib/hooks";
import { ApprovalCard, OutsideNote } from "../ui/approval";
import { FileLinks } from "../ui/attachments";
import { Button } from "../ui/button";
import { Confirm } from "../ui/dialog";
import { SelectField, TextArea } from "../ui/field";
import { Flag } from "../ui/flag";
import { CodeBlock, CopyButton, Markdown } from "../ui/markdown";
import { Loaded, Page, Panel, Rows, Section, TextLink, Time } from "../ui/page";
import { ValueList } from "../ui/schema-form";
import { CallMark, isActive, RiskTag, TaskStatusMark } from "../ui/status";
import { TaskRow } from "../ui/task-row";

const FRESH = [
  "GET /tasks/{task_id}",
  "GET /tasks/{task_id}/timeline",
  "GET /tasks",
  "GET /counts",
  "GET /overview",
] as const;

export default function Task() {
  const { id = "" } = useParams();
  const task = useGet("GET /tasks/{task_id}", { path: { task_id: id } });
  return task.data ? (
    <Detail task={task.data} />
  ) : (
    <Page title="Task" back={{ to: "/tasks", label: "Tasks" }}>
      <Loaded query={task}>{() => null}</Loaded>
    </Page>
  );
}

function Detail({ task }: { task: TaskDetail }) {
  const { byId } = useAgents();
  const agent = byId.get(task.agent_id ?? "");
  const pending = task.approvals.filter((a) => a.status === "pending");
  const back = task.parent_id
    ? { to: `/tasks/${task.parent_id}`, label: "Parent task" }
    : task.conversation_id && task.kind === "chat"
      ? { to: `/chat/${task.conversation_id}`, label: "Conversation" }
      : { to: "/tasks", label: "Tasks" };
  return (
    <Page
      title={task.title}
      back={back}
      intro={
        <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <TaskStatusMark status={task.status} />
          {agent && (
            <span className="flex items-center gap-2">
              <Flag avatar={agent.avatar} size={20} />
              <TextLink to={`/teammates/${agent.id}`}>{agent.name}</TextLink>
            </span>
          )}
          <span>
            {task.started_at ? (
              <>
                {duration(task.started_at, task.finished_at)}, started <Time at={task.started_at} />
              </>
            ) : (
              <>
                Created <Time at={task.created_at} />
              </>
            )}
          </span>
        </span>
      }
      actions={<Actions task={task} />}
    >
      <div className="grid grid-cols-1 gap-9 xl:grid-cols-[minmax(0,1fr)_21rem] xl:gap-10">
        <div className="grid min-w-0 grid-cols-1 content-start gap-9">
          {pending.length > 0 && (
            <div className="grid gap-3">
              {task.saw_untrusted && <OutsideNote />}
              {pending.map((approval) => (
                <ApprovalCard key={approval.id} approval={approval} showTask={false} />
              ))}
            </div>
          )}
          <Outcome task={task} name={agent?.name ?? "The teammate"} />
          <Facts receipt={task.receipt} />
          {task.subtasks.length > 0 && (
            <Section title="Handed to other teammates">
              <Rows>
                {task.subtasks.map((sub) => (
                  <TaskRow key={sub.id} task={sub} agent={byId.get(sub.agent_id ?? "")} />
                ))}
              </Rows>
            </Section>
          )}
          <Timeline task={task} />
        </div>
        <div className="grid min-w-0 grid-cols-1 content-start gap-9 md:grid-cols-2 xl:grid-cols-1">
          {task.plan.length > 0 && <Plan steps={task.plan} />}
          <Section title="Request">
            <Panel className="grid gap-3">
              <p className="max-h-80 overflow-y-auto whitespace-pre-wrap">
                {task.description || task.title}
              </p>
              <FileLinks files={task.attachments} />
            </Panel>
          </Section>
          {task.has_workspace && <Files task={task} />}
          <Section title="Details">
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 border-t pt-3 text-sm">
              <Fact name="Attempt">
                {task.attempt} of {task.max_attempts}
              </Fact>
              <Fact name="Model calls">{task.steps_used}</Fact>
              <Fact name="Tokens">
                {task.tokens_in.toLocaleString()} read, {task.tokens_out.toLocaleString()} written
              </Fact>
              {task.branch && <Fact name="Branch">{task.branch}</Fact>}
              {task.automation_id && (
                <Fact name="Started by">
                  <TextLink to={`/automations/${task.automation_id}`}>an automation</TextLink>
                </Fact>
              )}
              <Fact name="Outside text">
                {task.saw_untrusted ? "Yes, this task read some" : "None read"}
              </Fact>
            </dl>
          </Section>
        </div>
      </div>
    </Page>
  );
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{name}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

function Actions({ task }: { task: TaskDetail }) {
  const navigate = useNavigate();
  const path = { task_id: task.id };
  const stop = useAct("POST /tasks/{task_id}/cancel", { done: "Stopped", refresh: [...FRESH] });
  const resume = useAct("POST /tasks/{task_id}/resume", {
    done: "Started again",
    refresh: [...FRESH],
  });
  const remove = useAct("DELETE /tasks/{task_id}", {
    done: "Task deleted",
    refresh: ["GET /tasks", "GET /counts", "GET /overview"],
    onSuccess: () => void navigate("/tasks", { replace: true }),
  });
  if (isActive(task))
    return (
      <Button icon={StopIcon} busy={stop.isPending} onClick={() => stop.mutate({ path })}>
        Stop
      </Button>
    );
  return (
    <>
      {(task.status === "failed" || task.status === "cancelled") && (
        <Button
          look="primary"
          icon={ArrowClockwiseIcon}
          busy={resume.isPending}
          onClick={() => resume.mutate({ path, body: {} })}
        >
          Continue where it stopped
        </Button>
      )}
      {task.kind === "task" && !task.parent_id && (
        <Confirm
          title="Delete this task?"
          text="The task, its timeline and the files in its workspace are deleted. This cannot be undone."
          action="Delete task"
          onConfirm={() => remove.mutateAsync({ path })}
        >
          {(open) => (
            <Button icon={TrashIcon} onClick={open}>
              Delete
            </Button>
          )}
        </Confirm>
      )}
    </>
  );
}

/** The report, the question or the reason it stopped, and what can be done next. */
function Outcome({ task, name }: { task: TaskDetail; name: string }) {
  if (task.status === "pending") return <NotStarted task={task} />;
  return (
    <>
      {task.status === "needs_attention" && (
        <Section title={task.question ? `${name} asks` : "This needs you"}>
          <div className="grid gap-4 rounded-panel border border-signal-line bg-surface p-4 md:p-5">
            <Markdown text={task.question || task.status_reason} />
            <Answer task={task} name={name} />
          </div>
        </Section>
      )}
      {(task.status === "failed" || task.status === "cancelled") && task.status_reason && (
        <div className="rounded-panel border border-bad bg-bad-soft p-4">
          <p className="font-semibold">{task.status === "failed" ? "Why it failed" : "Stopped"}</p>
          <p className="mt-1 whitespace-pre-wrap">{task.status_reason}</p>
        </div>
      )}
      {task.result && (
        <Section
          title={task.status === "completed" ? "Report" : "Last report"}
          aside={<CopyButton text={task.result} />}
        >
          <Panel>
            <Markdown text={task.result} />
          </Panel>
        </Section>
      )}
      {task.status === "completed" && <FollowUp task={task} name={name} />}
    </>
  );
}

function NotStarted({ task }: { task: TaskDetail }) {
  const { agents } = useAgents();
  const [agentId, setAgentId] = useState(task.agent_id ?? agents[0]?.id ?? "");
  const assign = useAct("PATCH /tasks/{task_id}");
  const start = useAct("POST /tasks/{task_id}/resume", { done: "Started", refresh: [...FRESH] });
  const go = async () => {
    const path = { task_id: task.id };
    if (agentId !== task.agent_id) await assign.mutateAsync({ path, body: { agent_id: agentId } });
    await start.mutateAsync({ path, body: {} });
  };
  return (
    <Panel className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
      <SelectField
        label="Who should do this?"
        value={agentId}
        onChange={(event) => setAgentId(event.target.value)}
      >
        {!agentId && <option value="">Choose a teammate</option>}
        {agents.map((agent) => (
          <option key={agent.id} value={agent.id}>
            {agent.name}
          </option>
        ))}
      </SelectField>
      <Button
        look="primary"
        icon={PlayIcon}
        disabled={!agentId}
        busy={assign.isPending || start.isPending}
        onClick={() => void go().catch(() => undefined)}
      >
        Start task
      </Button>
    </Panel>
  );
}

function Answer({ task, name }: { task: TaskDetail; name: string }) {
  const [text, setText] = useState("");
  const path = { task_id: task.id };
  const resume = useAct("POST /tasks/{task_id}/resume", {
    done: `${name} continues`,
    refresh: [...FRESH],
    onSuccess: () => setText(""),
  });
  const complete = useAct("POST /tasks/{task_id}/complete", {
    done: "Marked as completed",
    refresh: [...FRESH],
  });
  return (
    <form
      className="grid gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        resume.mutate({ path, body: { message: text } });
      }}
    >
      <TextArea
        label={task.question ? "Your answer" : "What should happen next?"}
        optional={!task.question}
        rows={3}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <div className="flex flex-wrap gap-2">
        <Button
          look="signal"
          type="submit"
          busy={resume.isPending}
          disabled={Boolean(task.question) && !text.trim()}
        >
          {task.question ? "Send answer" : "Continue task"}
        </Button>
        <Button
          icon={CheckIcon}
          busy={complete.isPending}
          onClick={() => complete.mutate({ path })}
        >
          Mark as completed
        </Button>
      </div>
    </form>
  );
}

function FollowUp({ task, name }: { task: TaskDetail; name: string }) {
  const [text, setText] = useState("");
  const resume = useAct("POST /tasks/{task_id}/resume", {
    done: `${name} continues`,
    refresh: [...FRESH],
    onSuccess: () => setText(""),
  });
  if (task.parent_id || task.kind === "chat") return null;
  return (
    <form
      className="grid gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        resume.mutate({ path: { task_id: task.id }, body: { message: text } });
      }}
    >
      <TextArea
        label="Ask for changes"
        optional
        hint={`${name} remembers this task and keeps the files.`}
        rows={2}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      {text.trim() && (
        <div>
          <Button look="primary" type="submit" busy={resume.isPending}>
            Send to {name}
          </Button>
        </div>
      )}
    </form>
  );
}

/** Built from the record of actions, not from what the teammate says about them. */
export function Facts({ receipt }: { receipt: Receipt }) {
  const lines: { ok: boolean | null; text: ReactNode }[] = [];
  if (receipt.tests_passed !== null)
    lines.push({
      ok: receipt.tests_passed,
      text: receipt.tests_passed ? "The last test run passed." : "The last test run failed.",
    });
  for (const action of receipt.actions)
    lines.push({
      ok: action.status === "succeeded",
      text: `${action.summary.charAt(0).toUpperCase()}${action.summary.slice(1)}${action.status === "succeeded" ? "" : ` (${action.status.replace("_", " ")})`}`,
    });
  for (const text of receipt.unknown_outcome)
    lines.push({ ok: null, text: `${text}: interrupted, outcome unknown` });
  const more = [
    receipt.files_changed.length > 0 && {
      title: count(receipt.files_changed.length, "file changed", "files changed"),
      items: receipt.files_changed,
    },
    receipt.commands.length > 0 && {
      title: count(receipt.commands.length, "command run", "commands run"),
      items: receipt.commands.map(
        (c) =>
          `${c.command}  (${c.timed_out ? "timed out" : c.exit_code === 0 ? "succeeded" : `exit code ${c.exit_code}`})`,
      ),
    },
    receipt.pages_read.length > 0 && {
      title: count(receipt.pages_read.length, "page read", "pages read"),
      items: receipt.pages_read,
    },
  ].filter((m) => m !== false);
  if (lines.length === 0 && more.length === 0 && receipt.failed_calls === 0) return null;
  return (
    <Section title="What actually happened">
      <Panel className="grid gap-3">
        <p className="text-sm text-muted">Taken from the record of actions, not from the report.</p>
        {lines.length > 0 && (
          <ul className="grid gap-1.5">
            {lines.map((line, i) => {
              const Mark = line.ok === null ? WarningIcon : line.ok ? CheckCircleIcon : XCircleIcon;
              return (
                // biome-ignore lint/suspicious/noArrayIndexKey: a fixed record in a fixed order
                <li key={i} className="flex items-start gap-2">
                  <Mark
                    size={19}
                    weight="fill"
                    role="img"
                    aria-label={line.ok === null ? "Unknown" : line.ok ? "Done" : "Not done"}
                    className={cx("mt-0.5 shrink-0", line.ok ? "text-ok" : "text-bad")}
                  />
                  <span className="min-w-0">{line.text}</span>
                </li>
              );
            })}
          </ul>
        )}
        {more.map((group) => (
          <details key={group.title}>
            <summary className="min-h-8 font-medium">{group.title}</summary>
            <ul className="mt-1 grid gap-1 pl-5 font-mono text-sm">
              {group.items.map((item) => (
                <li key={item} className="[overflow-wrap:anywhere]">
                  {item}
                </li>
              ))}
            </ul>
          </details>
        ))}
        {receipt.failed_calls > 0 && (
          <p className="text-sm text-muted">
            {count(receipt.failed_calls, "action")} did not work along the way. The timeline shows
            why.
          </p>
        )}
      </Panel>
    </Section>
  );
}

const STEP = {
  pending: { icon: CircleDashedIcon, label: "To do", tone: "text-muted" },
  in_progress: { icon: CircleNotchIcon, label: "In progress", tone: "text-accent" },
  done: { icon: CheckCircleIcon, label: "Done", tone: "text-ok" },
  skipped: { icon: MinusCircleIcon, label: "Skipped", tone: "text-muted" },
} as const;

export function PlanList({ steps }: { steps: PlanStepOut[] }) {
  return (
    <ol className="grid gap-1.5">
      {steps.map((step, i) => {
        const look = STEP[step.status];
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: titles can repeat; the order is the identity
          <li key={i} className="flex items-start gap-2">
            <look.icon
              size={19}
              weight={step.status === "done" ? "fill" : "regular"}
              role="img"
              aria-label={look.label}
              className={cx("mt-0.5 shrink-0", look.tone)}
            />
            <span
              className={cx(
                "min-w-0",
                step.status === "in_progress" && "font-semibold",
                step.status === "skipped" && "text-muted line-through",
              )}
            >
              {step.title}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function Plan({ steps }: { steps: PlanStepOut[] }) {
  const done = steps.filter((s) => s.status === "done").length;
  return (
    <Section
      title="Plan"
      aside={<span className="text-sm text-muted">{`${done} of ${steps.length} done`}</span>}
    >
      <Panel>
        <PlanList steps={steps} />
      </Panel>
    </Section>
  );
}

function Files({ task }: { task: TaskDetail }) {
  const path = { task_id: task.id };
  const files = useGet(
    "GET /tasks/{task_id}/files",
    { path },
    { every: isActive(task) ? 10_000 : false },
  );
  const [showDiff, setShowDiff] = useState(false);
  const diff = useGet("GET /tasks/{task_id}/diff", { path }, { enabled: showDiff });
  return (
    <Section title="Files">
      <Loaded query={files} rows={2}>
        {(found) => (
          <div className="grid gap-3">
            {found.length === 0 ? (
              <p className="border-t pt-3 text-muted">The workspace is empty.</p>
            ) : (
              <Rows className="max-h-80 overflow-y-auto">
                {found.map((file) => (
                  <li key={file.path}>
                    <a
                      href={urlOf("GET /tasks/{task_id}/files/download", {
                        path,
                        query: { path: file.path },
                      })}
                      download
                      className="flex min-h-11 items-center gap-2 px-4 py-1.5 hover:bg-inset md:min-h-9"
                    >
                      <span className="min-w-0 flex-1 truncate" title={file.path}>
                        {file.path}
                      </span>
                      <span className="text-sm text-muted">{size(file.size)}</span>
                      <DownloadSimpleIcon
                        size={18}
                        className="shrink-0 text-muted"
                        aria-hidden="true"
                      />
                    </a>
                  </li>
                ))}
              </Rows>
            )}
            {task.branch && !showDiff && (
              <div>
                <Button small onClick={() => setShowDiff(true)}>
                  Show changes
                </Button>
              </div>
            )}
            {showDiff && (
              <Loaded query={diff} rows={1}>
                {(change) =>
                  change.diff ? (
                    <Diff text={change.diff} truncated={change.truncated} />
                  ) : (
                    <p className="text-muted">Nothing was changed.</p>
                  )
                }
              </Loaded>
            )}
          </div>
        )}
      </Loaded>
    </Section>
  );
}

function Diff({ text, truncated }: { text: string; truncated: boolean }) {
  return (
    <div>
      {truncated && <p className="mb-2 text-sm text-muted">Only the beginning is shown.</p>}
      <pre
        // biome-ignore lint/a11y/noNoninteractiveTabindex: keyboard users must be able to scroll it
        tabIndex={0}
        className="max-h-[70vh] overflow-auto rounded-control border bg-inset py-2 font-mono text-xs leading-relaxed"
      >
        {text.split("\n").map((line, i) => (
          <span
            // biome-ignore lint/suspicious/noArrayIndexKey: lines of a fixed text
            key={i}
            className={cx(
              "block w-max min-w-full px-3",
              line.startsWith("+") && !line.startsWith("+++") && "bg-ok-soft",
              line.startsWith("-") && !line.startsWith("---") && "bg-bad-soft",
              (line.startsWith("@@") || line.startsWith("diff ")) && "text-muted",
            )}
          >
            {line || " "}
          </span>
        ))}
      </pre>
    </div>
  );
}

function Timeline({ task }: { task: TaskDetail }) {
  const items = useGet("GET /tasks/{task_id}/timeline", { path: { task_id: task.id } });
  const [thoughts, setThoughts] = useState(false);
  const has = items.data?.some((i) => i.kind === "thinking") ?? false;
  return (
    <Section
      title="Timeline"
      aside={
        has && (
          <Button small look="quiet" aria-pressed={thoughts} onClick={() => setThoughts(!thoughts)}>
            {thoughts ? "Hide thinking" : "Show thinking"}
          </Button>
        )
      }
    >
      <Loaded query={items}>
        {(all) => (
          <ol className="relative ml-2 grid gap-4 border-l-2 pl-5">
            {all
              .filter((item) => thoughts || item.kind !== "thinking")
              .map((item) => (
                <Moment key={item.id} item={item} />
              ))}
          </ol>
        )}
      </Loaded>
    </Section>
  );
}

function Moment({ item }: { item: TimelineItem }) {
  const { tool } = item;
  const time = (
    <time dateTime={item.at} className="shrink-0 pt-px text-sm text-muted tabular-nums">
      {clock(item.at)}
    </time>
  );
  return (
    <li className="relative">
      <span
        aria-hidden="true"
        className={cx(
          "absolute top-1.5 -left-[1.6875rem] size-3 rounded-full border-2 border-ground",
          item.kind === "event" ? "bg-ink" : "bg-control",
        )}
      />
      {tool ? (
        <details className="group">
          <summary className="flex min-h-8 list-none items-start gap-2 [&::-webkit-details-marker]:hidden">
            <span className="pt-0.5">
              <CallMark status={tool.status} />
            </span>
            <span className="min-w-0 flex-1 underline-offset-2 group-hover:underline">
              {tool.summary || item.title}
            </span>
            <RiskTag risk={tool.risk} />
            {time}
          </summary>
          <div className="mt-2 grid gap-3 rounded-control border bg-surface p-3">
            {Object.keys(tool.arguments).length > 0 && <ValueList values={tool.arguments} />}
            {tool.result && <CodeBlock language="Result" text={tool.result} />}
          </div>
        </details>
      ) : (
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className={cx(item.kind === "event" && "font-medium")}>{item.title}</p>
            {item.body &&
              (item.kind === "thinking" ? (
                <p className="mt-1 border-l-2 pl-3 text-sm whitespace-pre-wrap text-muted">
                  {item.body}
                </p>
              ) : (
                <Markdown text={item.body} className="mt-1" />
              ))}
          </div>
          {time}
        </div>
      )}
    </li>
  );
}
