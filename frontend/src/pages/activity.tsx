import { ClockCounterClockwiseIcon } from "@phosphor-icons/react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { call } from "../api/client";
import { useAgents } from "../lib/hooks";
import { Button } from "../ui/button";
import { EventDays } from "../ui/event-list";
import { SelectField } from "../ui/field";
import { Empty, Failed, Loading, Page } from "../ui/page";

const KINDS = [
  ["", "Everything"],
  ["task", "Tasks"],
  ["action", "Actions in apps"],
  ["approval", "Approvals"],
  ["automation", "Automations"],
  ["agent", "Teammates"],
  ["integration", "Integrations"],
  ["mcp", "MCP servers"],
  ["memory", "Memory"],
  ["user", "Accounts"],
] as const;
const PAGE = 100;

export default function Activity() {
  const [params, setParams] = useSearchParams();
  const kind = params.get("kind") ?? "";
  const actor = params.get("by") ?? "";
  const agentId = params.get("teammate") ?? "";
  const { agents, byId } = useAgents();
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next, { replace: true });
  };
  const query = { kind, actor, limit: PAGE, ...(agentId ? { agent_id: agentId } : {}) };
  const events = useInfiniteQuery({
    queryKey: ["GET /activity", "pages", query],
    queryFn: ({ pageParam, signal }) =>
      call("GET /activity", {
        query: { ...query, ...(pageParam ? { before: pageParam } : {}) },
        signal,
      }),
    initialPageParam: 0,
    getNextPageParam: (page) => (page.length === PAGE ? page.at(-1)?.id : undefined),
    placeholderData: (old) => old,
  });
  const rows = events.data?.pages.flat() ?? [];
  return (
    <Page
      title="Activity"
      intro="A permanent record of what you, your teammates and the system did."
    >
      <div className="mb-6 grid gap-3 sm:grid-cols-3">
        <SelectField label="Show" value={kind} onChange={(e) => set("kind", e.target.value)}>
          {KINDS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </SelectField>
        <SelectField label="Done by" value={actor} onChange={(e) => set("by", e.target.value)}>
          <option value="">Anyone</option>
          <option value="user">You</option>
          <option value="agent">A teammate</option>
          <option value="system">The system</option>
        </SelectField>
        <SelectField
          label="Teammate"
          value={agentId}
          onChange={(e) => set("teammate", e.target.value)}
        >
          <option value="">Every teammate</option>
          {agents.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </SelectField>
      </div>
      {events.error && rows.length === 0 ? (
        <Failed error={events.error} retry={events.refetch} />
      ) : events.isPending ? (
        <Loading rows={8} />
      ) : rows.length === 0 ? (
        <Empty icon={ClockCounterClockwiseIcon} title="Nothing recorded">
          {kind || actor || agentId
            ? "Nothing matches this selection."
            : "Your first task will show up here."}
        </Empty>
      ) : (
        <>
          <EventDays events={rows} byId={byId} />
          {events.hasNextPage && (
            <div className="mt-5 text-center">
              <Button busy={events.isFetchingNextPage} onClick={() => void events.fetchNextPage()}>
                Show older entries
              </Button>
            </div>
          )}
        </>
      )}
    </Page>
  );
}
