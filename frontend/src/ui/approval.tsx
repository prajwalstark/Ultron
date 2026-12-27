import { CheckIcon, PencilSimpleIcon, WarningIcon, XIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import { useAct } from "../api/queries";
import type { AgentOut, ApprovalOut } from "../api/types";
import { useAgents } from "../lib/hooks";
import { Button } from "./button";
import { ErrorText, TextField } from "./field";
import { Flag } from "./flag";
import { Time } from "./page";
import { SchemaForm, ValueList, type Values } from "./schema-form";
import { RiskTag } from "./status";

const FRESH = ["GET /approvals", "GET /counts", "GET /overview", "GET /tasks/{task_id}"] as const;

/** One action that waits for a decision, shown exactly as it would run. */
export function ApprovalCard({
  approval,
  showTask = true,
  heading: Heading = "h3",
}: {
  approval: ApprovalOut;
  showTask?: boolean;
  /** Its place below the other headings of the page. */
  heading?: "h2" | "h3";
}) {
  const { byId } = useAgents();
  const agent = approval.agent_id ? byId.get(approval.agent_id) : undefined;
  const [mode, setMode] = useState<"view" | "edit" | "reject">("view");
  const [values, setValues] = useState<Values>(approval.arguments);
  const [note, setNote] = useState("");
  const approve = useAct("POST /approvals/{approval_id}/approve", {
    quiet: true,
    done: mode === "edit" ? "Approved with your changes" : "Approved",
    refresh: [...FRESH],
  });
  const reject = useAct("POST /approvals/{approval_id}/reject", {
    quiet: true,
    done: "Rejected",
    refresh: [...FRESH],
  });
  const path = { approval_id: approval.id };
  const error = approve.error ?? reject.error;
  const editable = Object.keys((approval.parameters["properties"] ?? {}) as object).length > 0;
  const busy = approve.isPending || reject.isPending || approve.isSuccess || reject.isSuccess;
  return (
    <article className="overflow-hidden rounded-panel border border-signal-line bg-surface">
      <header className="flex items-start gap-3 bg-signal-soft px-4 py-3">
        {agent && <Flag avatar={agent.avatar} size={28} className="mt-0.5" />}
        <div className="min-w-0 flex-1">
          <Heading className="font-semibold">
            <Ask agent={agent} summary={approval.summary} />
          </Heading>
          <p className="text-sm">{approval.reason}</p>
        </div>
        <RiskTag risk={approval.risk} />
      </header>
      <div className="grid gap-4 p-4">
        {mode === "edit" ? (
          <SchemaForm
            schema={approval.parameters}
            values={values}
            onChange={setValues}
            errors={approve.error instanceof ApiError ? approve.error.fields : {}}
          />
        ) : (
          <ValueList values={approval.arguments} />
        )}
        {mode === "reject" && (
          <TextField
            label={`What should ${agent?.name ?? "the teammate"} do instead?`}
            optional
            autoFocus
            value={note}
            maxLength={2000}
            onChange={(event) => setNote(event.target.value)}
          />
        )}
        {error && <ErrorText>{error.message}</ErrorText>}
        <div className="flex flex-wrap items-center gap-2">
          {mode === "view" && (
            <>
              <Button
                look="signal"
                icon={CheckIcon}
                busy={approve.isPending}
                disabled={busy}
                onClick={() => approve.mutate({ path, body: {} })}
              >
                Approve
              </Button>
              {editable && (
                <Button icon={PencilSimpleIcon} disabled={busy} onClick={() => setMode("edit")}>
                  Edit first
                </Button>
              )}
              <Button icon={XIcon} disabled={busy} onClick={() => setMode("reject")}>
                Reject
              </Button>
            </>
          )}
          {mode === "edit" && (
            <>
              <Button
                look="signal"
                icon={CheckIcon}
                busy={approve.isPending}
                disabled={busy}
                onClick={() => approve.mutate({ path, body: { arguments: values } })}
              >
                Approve with changes
              </Button>
              <Button
                onClick={() => {
                  setValues(approval.arguments);
                  approve.reset();
                  setMode("view");
                }}
              >
                Discard changes
              </Button>
            </>
          )}
          {mode === "reject" && (
            <>
              <Button
                look="danger"
                busy={reject.isPending}
                disabled={busy}
                onClick={() => reject.mutate({ path, body: { note } })}
              >
                Reject action
              </Button>
              <Button onClick={() => setMode("view")}>Back</Button>
            </>
          )}
          <span className="ml-auto text-sm text-muted">
            <Time at={approval.created_at} />
            {showTask && (
              <>
                {", "}
                <Link
                  to={`/tasks/${approval.task_id}`}
                  className="font-medium text-accent underline underline-offset-2"
                >
                  see the task
                </Link>
              </>
            )}
          </span>
        </div>
      </div>
    </article>
  );
}

function Ask({ agent, summary }: { agent: AgentOut | undefined; summary: string }) {
  // "GET" keeps its capitals, "Send an email" becomes part of the sentence.
  const text = /^[A-Z][a-z]/.test(summary)
    ? summary.charAt(0).toLowerCase() + summary.slice(1)
    : summary;
  return (
    <>
      {agent?.name ?? "A teammate"} wants to {text}
    </>
  );
}

/** Shown when a task has read text from outsiders, who may have tried to steer it. */
export function OutsideNote() {
  return (
    <p className="flex items-start gap-2 rounded-control bg-inset px-3 py-2.5 text-sm">
      <WarningIcon size={18} className="mt-px shrink-0" aria-hidden="true" />
      This task has read text written by outsiders, such as web pages or email. Check that each
      action is something you asked for.
    </p>
  );
}
