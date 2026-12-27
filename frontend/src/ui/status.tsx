import {
  CheckCircleIcon,
  CircleDashedIcon,
  CircleNotchIcon,
  ClockIcon,
  HandPalmIcon,
  type Icon,
  MinusCircleIcon,
  QuestionIcon,
  UsersThreeIcon,
  WarningIcon,
  XCircleIcon,
} from "@phosphor-icons/react";
import type { StepOut, TaskOut, ToolOut } from "../api/types";
import { cx } from "../lib/cx";

type TaskStatus = TaskOut["status"];
interface Look {
  label: string;
  icon: Icon;
  tone: string;
  spin?: boolean;
}

const TASK: Record<TaskStatus, Look> = {
  pending: { label: "Not started", icon: CircleDashedIcon, tone: "text-muted" },
  queued: { label: "In the queue", icon: ClockIcon, tone: "text-muted" },
  running: { label: "Running", icon: CircleNotchIcon, tone: "text-accent", spin: true },
  waiting_subtasks: { label: "Waiting for teammates", icon: UsersThreeIcon, tone: "text-accent" },
  waiting_approval: {
    label: "Needs approval",
    icon: HandPalmIcon,
    tone: "bg-signal text-on-signal px-2 rounded-control",
  },
  needs_attention: {
    label: "Needs you",
    icon: QuestionIcon,
    tone: "bg-signal text-on-signal px-2 rounded-control",
  },
  completed: { label: "Completed", icon: CheckCircleIcon, tone: "text-ok" },
  failed: { label: "Failed", icon: XCircleIcon, tone: "text-bad" },
  cancelled: { label: "Stopped", icon: MinusCircleIcon, tone: "text-muted" },
};

export const ACTIVE: TaskStatus[] = ["queued", "running", "waiting_subtasks", "waiting_approval"];
export const isActive = (task: { status: TaskStatus }) => ACTIVE.includes(task.status);
export const taskLabel = (status: TaskStatus) => TASK[status].label;

function Mark({ look, className }: { look: Look; className?: string | undefined }) {
  return (
    <span
      className={cx(
        "inline-flex min-h-6 shrink-0 items-center gap-1.5 text-sm font-semibold whitespace-nowrap",
        look.tone,
        className,
      )}
    >
      <look.icon
        size={17}
        weight="bold"
        className={cx(look.spin && "animate-spin")}
        aria-hidden="true"
      />
      {look.label}
    </span>
  );
}

export function TaskStatusMark({ status, className }: { status: TaskStatus; className?: string }) {
  return <Mark look={TASK[status]} className={className} />;
}

const CALL: Record<StepOut["status"], Look> = {
  requested: { label: "About to run", icon: CircleDashedIcon, tone: "text-muted" },
  awaiting_approval: { label: "Waits for your approval", icon: HandPalmIcon, tone: "text-ink" },
  running: { label: "Running", icon: CircleNotchIcon, tone: "text-accent", spin: true },
  waiting: { label: "Waiting", icon: ClockIcon, tone: "text-muted" },
  succeeded: { label: "Done", icon: CheckCircleIcon, tone: "text-ok" },
  failed: { label: "Failed", icon: XCircleIcon, tone: "text-bad" },
  denied: { label: "Not allowed", icon: MinusCircleIcon, tone: "text-bad" },
  rejected: { label: "You rejected this", icon: MinusCircleIcon, tone: "text-muted" },
  interrupted: { label: "Interrupted, outcome unknown", icon: WarningIcon, tone: "text-bad" },
};

/** The state of one action. Only the icon is visible; its meaning is read aloud and on hover. */
export function CallMark({ status }: { status: StepOut["status"] }) {
  const look = CALL[status];
  return (
    <span className={cx("inline-flex shrink-0", look.tone)} title={look.label}>
      <look.icon size={18} className={cx(look.spin && "animate-spin")} aria-hidden="true" />
      <span className="sr-only">{look.label}:</span>
    </span>
  );
}

const CONNECTION: Record<string, Look> = {
  connected: { label: "Connected", icon: CheckCircleIcon, tone: "text-ok" },
  error: { label: "Not working", icon: WarningIcon, tone: "text-bad" },
  disabled: { label: "Off", icon: MinusCircleIcon, tone: "text-muted" },
  unknown: { label: "Not tested", icon: CircleDashedIcon, tone: "text-muted" },
};

export function ConnectionMark({ status }: { status: string }) {
  const look = CONNECTION[status] ?? CONNECTION["unknown"];
  return look ? <Mark look={look} /> : null;
}

const RISKS: Record<ToolOut["risk"], { label: string; text: string }> = {
  internal: { label: "Internal", text: "Planning, notes and reporting back." },
  read: { label: "Reads", text: "Looks at data and changes nothing." },
  workspace: { label: "Workspace", text: "Changes only the task's own isolated workspace." },
  write: { label: "Changes", text: "Changes data in an app. This can be undone." },
  send: { label: "Sends", text: "Reaches other people or publishes something." },
  destructive: { label: "Permanent", text: "Deletes, or does something that cannot be undone." },
};
export const RISK_ORDER = Object.keys(RISKS) as ToolOut["risk"][];
export const riskLabel = (risk: ToolOut["risk"]) => RISKS[risk].label;
export const riskText = (risk: ToolOut["risk"]) => RISKS[risk].text;

/** How far an action reaches. */
export function RiskTag({ risk }: { risk: string }) {
  const found = RISKS[risk as ToolOut["risk"]];
  if (!found) return null;
  const strong = risk === "destructive";
  return (
    <span
      title={found.text}
      className={cx(
        "inline-flex shrink-0 rounded-control border px-1.5 text-xs font-medium",
        strong ? "border-bad text-bad" : "border-line text-muted",
      )}
    >
      {found.label}
    </span>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-1.5 overflow-hidden rounded-full bg-hover"
    >
      <div
        className="h-full origin-left rounded-full bg-accent transition-transform duration-300"
        style={{ transform: `scaleX(${value / 100})` }}
      />
    </div>
  );
}
