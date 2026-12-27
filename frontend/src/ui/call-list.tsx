import type { CallOut } from "../api/types";
import { TextLink, Time } from "./page";
import { labelOf } from "./schema-form";
import { CallMark } from "./status";

/** What teammates did with an app or server, with the answer it gave. */
export function CallList({ calls }: { calls: CallOut[] }) {
  if (calls.length === 0)
    return <p className="border-t pt-3 text-muted">No teammate has used it yet.</p>;
  return (
    <ul className="divide-y overflow-hidden rounded-panel border bg-surface">
      {calls.map((call) => (
        <li key={call.id}>
          <details>
            <summary className="flex min-h-12 flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2.5">
              <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
                {call.summary || labelOf(call.name)}
              </span>
              <CallMark status={call.status} />
              <Time at={call.created_at} className="text-sm text-muted" />
            </summary>
            <div className="grid gap-2 border-t px-4 py-3">
              <pre className="max-h-80 overflow-auto rounded-control bg-inset p-3 font-mono text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">
                {call.result || "No answer yet."}
              </pre>
              <p>
                <TextLink to={`/tasks/${call.task_id}`}>See the task</TextLink>
              </p>
            </div>
          </details>
        </li>
      ))}
    </ul>
  );
}
