import { CaretRightIcon, PlayIcon, StopIcon } from "@phosphor-icons/react";
import { memo, useEffect } from "react";
import { Link } from "react-router";
import { useAct, useGet } from "../api/queries";
import type { AgentOut, MessageOut, StepOut } from "../api/types";
import { cx } from "../lib/cx";
import { clock, count, dateTime, duration } from "../lib/format";
import { useNow } from "../lib/hooks";
import { dropDraft, useLive } from "../lib/live";
import { ApprovalCard, OutsideNote } from "../ui/approval";
import { FileLinks } from "../ui/attachments";
import { Button } from "../ui/button";
import { Flag } from "../ui/flag";
import { CopyButton, Markdown } from "../ui/markdown";
import { CallMark, RiskTag } from "../ui/status";
import { PlanList } from "./task";

interface MessageProps {
  message: MessageOut;
  agent: AgentOut | undefined;
}

export const MessageView = memo(function MessageView({ message, agent }: MessageProps) {
  return message.role === "user" ? (
    <OwnMessage message={message} />
  ) : (
    <Reply message={message} agent={agent} />
  );
});

function At({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={dateTime(iso)} className="text-sm text-muted tabular-nums">
      {clock(iso)}
    </time>
  );
}

function OwnMessage({ message }: { message: MessageOut }) {
  return (
    <li className="grid justify-items-end gap-1.5 pl-10">
      <h2 className="sr-only">You</h2>
      {message.content && (
        <p className="max-w-full rounded-panel rounded-br-flag bg-accent-soft px-4 py-2.5 whitespace-pre-wrap [overflow-wrap:anywhere]">
          {message.content}
        </p>
      )}
      <FileLinks files={message.attachments} />
      <At iso={message.created_at} />
    </li>
  );
}

function Reply({ message, agent }: MessageProps) {
  const active =
    message.status === "queued" || message.status === "working" || message.status === "waiting";
  const draft = useLive((state) => state.drafts[message.id]);
  const text = message.content || draft?.text || "";
  // The saved text replaces the streamed one, which stays visible until then.
  const saved = !active && Boolean(message.content);
  useEffect(() => {
    if (saved) dropDraft(message.id);
  }, [saved, message.id]);
  const stop = useAct("POST /messages/{message_id}/stop", { refresh: ["GET /conversations"] });
  const path = { message_id: message.id };
  const thinking = message.thinking || draft?.thinking || "";
  return (
    <li className="flex gap-3">
      {agent ? (
        <Flag avatar={agent.avatar} size={28} className="mt-0.5" />
      ) : (
        <span className="mt-0.5 size-7 shrink-0 rounded-flag border border-dashed" />
      )}
      <div className="grid min-w-0 flex-1 gap-2.5">
        <div className="flex flex-wrap items-baseline gap-x-2.5">
          <h2 className="text-base font-semibold">{agent?.name ?? "Former teammate"}</h2>
          <At iso={message.created_at} />
        </div>
        <Work message={message} thinking={thinking} active={active} />
        {message.status === "waiting" && (
          <Waiting message={message} name={agent?.name ?? "The teammate"} />
        )}
        {text && (
          <div aria-live={active ? "off" : undefined}>
            <Markdown text={text} />
          </div>
        )}
        {active && message.status !== "waiting" && (
          <div className="flex flex-wrap items-center gap-3">
            <Progress message={message} writing={Boolean(text)} broken={draft?.broken ?? false} />
            <Button
              small
              icon={StopIcon}
              busy={stop.isPending}
              onClick={() => stop.mutate({ path })}
            >
              Stop
            </Button>
          </div>
        )}
        {(message.status === "stopped" || message.status === "failed") && (
          <Interrupted message={message} />
        )}
        {!active && (
          <div className="-ml-2 flex flex-wrap items-center gap-1">
            {text && <CopyButton text={text} />}
            {message.task && message.steps.length > 0 && (
              <Link
                to={`/tasks/${message.task.id}`}
                className="inline-flex min-h-8 items-center rounded-control px-2 text-sm text-muted hover:bg-hover hover:text-ink pointer-coarse:min-h-11"
              >
                Full record
              </Link>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

/** What the teammate is doing right now, with the time so far. */
function Progress({
  message,
  writing,
  broken,
}: {
  message: MessageOut;
  writing: boolean;
  broken: boolean;
}) {
  useNow(1000);
  const step = message.steps.findLast((s) => s.status === "running");
  const text =
    message.status === "queued"
      ? "In the queue"
      : message.task?.status === "waiting_subtasks"
        ? "Waiting for teammates"
        : step
          ? step.summary
          : broken
            ? "Writing. The complete text appears when it is finished"
            : writing
              ? "Writing"
              : "Thinking";
  return (
    <span className="flex min-w-0 items-center gap-2 text-sm text-muted">
      <span aria-hidden="true" className="size-2 shrink-0 animate-pulse rounded-full bg-accent" />
      <span role="status" className="min-w-0">
        {text}
      </span>
      {message.task?.started_at && (
        <span className="shrink-0 tabular-nums">{duration(message.task.started_at, null)}</span>
      )}
    </span>
  );
}

function StepLine({ step }: { step: StepOut }) {
  return (
    <li className="flex items-start gap-2 text-sm">
      <CallMark status={step.status} />
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{step.summary || step.name}</span>
      {step.risk && step.risk !== "internal" && <RiskTag risk={step.risk} />}
    </li>
  );
}

/** Plan, actions and thinking. Open while the work is going on, folded away afterwards. */
function Work({
  message,
  thinking,
  active,
}: {
  message: MessageOut;
  thinking: string;
  active: boolean;
}) {
  // An action that waits for a decision has its own card.
  const steps = message.steps.filter((step) => step.status !== "awaiting_approval");
  const plan = message.task?.plan ?? [];
  if (steps.length === 0 && plan.length === 0 && !thinking) return null;
  const failed = steps.filter((s) => s.status === "failed" || s.status === "denied").length;
  const title = active
    ? steps.length > 0
      ? count(steps.length, "action")
      : "Thinking"
    : steps.length > 0
      ? `${count(steps.length, "action")}${failed ? `, ${failed} did not work` : ""}`
      : "How the answer came about";
  return (
    <details open={active && (steps.length > 0 || plan.length > 0)} className="group">
      <summary className="inline-flex min-h-8 list-none items-center gap-1.5 text-sm text-muted hover:text-ink pointer-coarse:min-h-11 [&::-webkit-details-marker]:hidden">
        <CaretRightIcon
          size={14}
          aria-hidden="true"
          className="transition-transform duration-100 group-open:rotate-90"
        />
        {title}
      </summary>
      <div className="mt-1 grid gap-3 border-l-2 pl-4">
        {plan.length > 0 && <PlanList steps={plan} />}
        {steps.length > 0 && (
          <ul className="grid gap-1.5">
            {(active ? steps.slice(-6) : steps).map((step) => (
              <StepLine key={step.id} step={step} />
            ))}
          </ul>
        )}
        {thinking && (
          <div className={cx("max-h-56 overflow-y-auto text-sm whitespace-pre-wrap text-muted")}>
            {thinking}
          </div>
        )}
      </div>
    </details>
  );
}

function Waiting({ message, name }: { message: MessageOut; name: string }) {
  const approvals = useGet("GET /approvals", { query: { status: "pending" } });
  const mine = approvals.data?.filter((a) => a.task_id === message.task_id) ?? [];
  if (mine.length > 0)
    return (
      <div className="grid gap-3">
        {message.task?.saw_untrusted && <OutsideNote />}
        {mine.map((approval) => (
          <ApprovalCard key={approval.id} approval={approval} showTask={false} />
        ))}
      </div>
    );
  if (message.task?.status !== "needs_attention") return null;
  return (
    <div className="rounded-panel border border-signal-line bg-signal-soft px-4 py-3">
      <p className="font-semibold">{name} needs you</p>
      {message.task.status_reason && !message.content && <p>{message.task.status_reason}</p>}
      <p className="mt-1">
        <Link to={`/tasks/${message.task.id}`} className="font-medium underline underline-offset-2">
          Open the task to answer
        </Link>
      </p>
    </div>
  );
}

function Interrupted({ message }: { message: MessageOut }) {
  const again = useAct("POST /messages/{message_id}/continue", { refresh: ["GET /conversations"] });
  const failed = message.status === "failed";
  return (
    <div
      className={cx(
        "flex flex-wrap items-center justify-between gap-3 rounded-panel border px-4 py-2.5",
        failed && "border-bad bg-bad-soft",
      )}
    >
      <p className="min-w-0 flex-1 basis-60">
        {failed ? message.task?.status_reason || "This reply failed." : "You stopped this reply."}
      </p>
      <Button
        small
        icon={PlayIcon}
        busy={again.isPending}
        onClick={() => again.mutate({ path: { message_id: message.id } })}
      >
        {failed ? "Try again" : "Continue"}
      </Button>
    </div>
  );
}
