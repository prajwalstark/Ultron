import { HandPalmIcon } from "@phosphor-icons/react";
import { useSearchParams } from "react-router";
import { useGet } from "../api/queries";
import { useAgents } from "../lib/hooks";
import { ApprovalCard } from "../ui/approval";
import { Empty, Loaded, Page, Rows, Section, TabLinks, TextLink, Time } from "../ui/page";
import { TaskRow } from "../ui/task-row";

const OUTCOME: Record<string, string> = {
  approved: "Approved",
  rejected: "Rejected",
  withdrawn: "No longer needed",
};

export default function Approvals() {
  const [params] = useSearchParams();
  const decided = params.get("view") === "decided";
  const counts = useGet("GET /counts");
  const waiting = (counts.data?.approvals ?? 0) + (counts.data?.attention ?? 0);
  return (
    <Page
      title="Needs you"
      narrow
      intro="Teammates stop here before they send, publish, delete or change something outside their workspace."
    >
      <TabLinks
        label="Requests"
        items={[
          { to: "/approvals", label: "Waiting", current: !decided, count: waiting, signal: true },
          { to: "/approvals?view=decided", label: "Decided", current: decided },
        ]}
      />
      {decided ? <Decided /> : <Waiting />}
    </Page>
  );
}

function Waiting() {
  const approvals = useGet("GET /approvals", { query: { status: "pending" } });
  const stuck = useGet("GET /tasks", { query: { filter: "attention" } });
  const { byId } = useAgents();
  return (
    <Loaded query={approvals} rows={2}>
      {(requests) => {
        const tasks = stuck.data?.tasks ?? [];
        if (requests.length === 0 && tasks.length === 0)
          return (
            <Empty icon={HandPalmIcon} title="Nothing is waiting for you">
              When a teammate needs a decision, it appears here and on the bell. What a teammate may
              do without asking is set <TextLink to="/teammates">on the teammate</TextLink>.
            </Empty>
          );
        return (
          <div className="grid gap-8">
            {requests.length > 0 && (
              <div className="grid gap-4">
                {requests.map((request) => (
                  <ApprovalCard key={request.id} approval={request} heading="h2" />
                ))}
              </div>
            )}
            {tasks.length > 0 && (
              <Section title="Tasks that need an answer">
                <Rows>
                  {tasks.map((task) => (
                    <TaskRow key={task.id} task={task} agent={byId.get(task.agent_id ?? "")} />
                  ))}
                </Rows>
              </Section>
            )}
          </div>
        );
      }}
    </Loaded>
  );
}

function Decided() {
  const approvals = useGet("GET /approvals", { query: { status: "decided" } });
  const { byId } = useAgents();
  return (
    <Loaded query={approvals}>
      {(requests) =>
        requests.length === 0 ? (
          <Empty icon={HandPalmIcon} title="No decisions yet">
            Every approval and rejection is kept here.
          </Empty>
        ) : (
          <Rows>
            {requests.map((request) => (
              <li key={request.id} className="px-4 py-3">
                <p>
                  <strong className="font-semibold">
                    {OUTCOME[request.status]}
                    {request.edited && " with changes"}:
                  </strong>{" "}
                  {request.summary}
                </p>
                {request.note && <p className="text-sm text-muted">Your note: {request.note}</p>}
                <p className="text-sm text-muted">
                  {byId.get(request.agent_id ?? "")?.name ?? "A former teammate"},{" "}
                  <Time at={request.decided_at ?? request.created_at} />,{" "}
                  <TextLink to={`/tasks/${request.task_id}`}>see the task</TextLink>
                </p>
              </li>
            ))}
          </Rows>
        )
      }
    </Loaded>
  );
}
