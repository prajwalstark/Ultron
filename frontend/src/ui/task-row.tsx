import { StopIcon } from "@phosphor-icons/react";
import { Link } from "react-router";
import { useAct } from "../api/queries";
import type { AgentOut, TaskOut } from "../api/types";
import { currentStep } from "../lib/format";
import { IconButton } from "./button";
import { Flag } from "./flag";
import { Time } from "./page";
import { isActive, Progress, TaskStatusMark } from "./status";

export function StopButton({ task }: { task: TaskOut }) {
  const stop = useAct("POST /tasks/{task_id}/cancel", {
    done: "Stopped",
    refresh: ["GET /tasks", "GET /tasks/{task_id}", "GET /overview", "GET /counts"],
  });
  return (
    <IconButton
      icon={StopIcon}
      label={`Stop: ${task.title}`}
      disabled={stop.isPending}
      onClick={() => stop.mutate({ path: { task_id: task.id } })}
    />
  );
}

export function TaskRow({ task, agent }: { task: TaskOut; agent: AgentOut | undefined }) {
  const active = isActive(task);
  const detail = active || task.status === "needs_attention" ? currentStep(task) : "";
  return (
    <li className="relative flex items-start gap-3 px-4 py-3.5 hover:bg-inset">
      {agent ? (
        <Flag avatar={agent.avatar} size={26} className="mt-0.5" />
      ) : (
        <span className="mt-0.5 size-6.5 shrink-0 rounded-flag border border-dashed border-control" />
      )}
      <div className="min-w-0 flex-1">
        <Link
          to={`/tasks/${task.id}`}
          className="line-clamp-2 font-semibold after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-accent"
        >
          {task.title}
        </Link>
        {detail && <p className="truncate text-sm text-muted">{detail}</p>}
        <p className="mt-0.5 flex flex-wrap items-center gap-x-3 text-sm text-muted">
          <TaskStatusMark status={task.status} />
          <span>{agent?.name ?? "No teammate"}</span>
          <Time at={task.finished_at ?? task.last_activity_at} />
        </p>
        {active && task.plan.length > 0 && (
          <div className="mt-2 max-w-sm">
            <Progress value={task.progress} label={`Progress of ${task.title}`} />
          </div>
        )}
      </div>
      {active && (
        <div className="relative z-10">
          <StopButton task={task} />
        </div>
      )}
    </li>
  );
}
