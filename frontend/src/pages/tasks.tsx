import { ListChecksIcon, MagnifyingGlassIcon, PlusIcon } from "@phosphor-icons/react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { call } from "../api/client";
import type { Endpoints } from "../api/types";
import { useAgents, useSettled } from "../lib/hooks";
import { Button } from "../ui/button";
import { Empty, Failed, Loading, Page, Rows, TabLinks } from "../ui/page";
import { TaskRow } from "../ui/task-row";
import { useNewTask } from "./new-task";

type Filter = NonNullable<Endpoints["GET /tasks"]["query"]["filter"]>;
const FILTERS: { key: Filter; label: string; signal?: boolean }[] = [
  { key: "all", label: "All" },
  { key: "running", label: "Running" },
  { key: "approval", label: "Needs approval", signal: true },
  { key: "attention", label: "Needs an answer", signal: true },
  { key: "completed", label: "Completed" },
  { key: "failed", label: "Failed or stopped" },
];

const NOTHING: Record<string, string> = {
  running: "No task is running.",
  approval: "No task is waiting for your approval.",
  attention: "No task is waiting for an answer.",
  completed: "No task is completed yet.",
  failed: "No task has failed or was stopped.",
};

export default function Tasks() {
  const [params, setParams] = useSearchParams();
  const filter = FILTERS.find((f) => f.key === params.get("filter"))?.key ?? "all";
  const agentId = params.get("teammate") ?? "";
  const [search, setSearch] = useState(params.get("q") ?? "");
  const q = useSettled(search.trim());
  const { agents, byId } = useAgents();
  const { show } = useNewTask();

  useEffect(() => {
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        if (q) next.set("q", q);
        else next.delete("q");
        return next;
      },
      { replace: true },
    );
  }, [q, setParams]);

  const query = { filter, ...(q ? { q } : {}), ...(agentId ? { agent_id: agentId } : {}) };
  const tasks = useInfiniteQuery({
    queryKey: ["GET /tasks", "pages", query],
    queryFn: ({ pageParam, signal }) =>
      call("GET /tasks", {
        query: { ...query, ...(pageParam ? { before: pageParam } : {}) },
        signal,
      }),
    initialPageParam: "",
    getNextPageParam: (page) => page.next_before ?? undefined,
    placeholderData: (old) => old,
  });
  const rows = tasks.data?.pages.flatMap((page) => page.tasks) ?? [];
  const counts = tasks.data?.pages[0]?.counts ?? {};
  const linkTo = (key: string) => {
    const next = new URLSearchParams(params);
    if (key === "all") next.delete("filter");
    else next.set("filter", key);
    return `/tasks?${next}`;
  };
  const narrowed = Boolean(q || agentId);
  return (
    <Page
      title="Tasks"
      actions={
        <Button
          look="primary"
          icon={PlusIcon}
          onClick={() => show(agentId ? { agentId } : undefined)}
        >
          New task
        </Button>
      }
    >
      <TabLinks
        label="Filter by status"
        items={FILTERS.map((f) => ({
          to: linkTo(f.key),
          label: f.label,
          current: f.key === filter,
          count: counts[f.key],
          signal: f.signal ?? false,
        }))}
      />
      <div className="mb-4 flex flex-wrap gap-2">
        <label className="relative min-w-0 flex-1 basis-56">
          <span className="sr-only">Search tasks</span>
          <MagnifyingGlassIcon
            size={18}
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted"
          />
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search by title"
            className="h-11 w-full rounded-control border border-control bg-surface pr-3 pl-9 placeholder:text-muted md:h-10"
          />
        </label>
        <select
          aria-label="Teammate"
          value={agentId}
          onChange={(event) => {
            const next = new URLSearchParams(params);
            if (event.target.value) next.set("teammate", event.target.value);
            else next.delete("teammate");
            setParams(next);
          }}
          className="h-11 rounded-control border border-control bg-surface px-3 md:h-10"
        >
          <option value="">Every teammate</option>
          {agents.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </select>
      </div>
      {tasks.error && rows.length === 0 ? (
        <Failed error={tasks.error} retry={tasks.refetch} />
      ) : tasks.isPending ? (
        <Loading rows={6} />
      ) : rows.length > 0 ? (
        <>
          <Rows>
            {rows.map((task) => (
              <TaskRow key={task.id} task={task} agent={byId.get(task.agent_id ?? "")} />
            ))}
          </Rows>
          {tasks.hasNextPage && (
            <div className="mt-4 text-center">
              <Button busy={tasks.isFetchingNextPage} onClick={() => void tasks.fetchNextPage()}>
                Show older tasks
              </Button>
            </div>
          )}
        </>
      ) : filter !== "all" || narrowed ? (
        <p className="border-t pt-4 text-muted">
          {narrowed ? "No task matches your search." : NOTHING[filter]}
        </p>
      ) : (
        <Empty
          icon={ListChecksIcon}
          title="No tasks yet"
          action={
            <Button look="primary" icon={PlusIcon} onClick={() => show()}>
              New task
            </Button>
          }
        >
          A task is a piece of work with a result, such as a report or a code change. It keeps
          running when you close this page, and survives a restart of the server.
        </Empty>
      )}
    </Page>
  );
}
