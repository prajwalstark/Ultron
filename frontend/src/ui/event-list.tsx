import { GearSixIcon, UserIcon } from "@phosphor-icons/react";
import { Link } from "react-router";
import type { AgentOut, EventOut } from "../api/types";
import { clock, dayOf } from "../lib/format";
import { Flag } from "./flag";
import { Rows, Time } from "./page";

function Actor({ event, agent }: { event: EventOut; agent: AgentOut | undefined }) {
  if (event.actor === "agent" && agent)
    return <Flag avatar={agent.avatar} size={20} className="mt-0.5" />;
  const Mark = event.actor === "user" ? UserIcon : GearSixIcon;
  return <Mark size={20} className="mt-0.5 shrink-0 text-muted" aria-hidden="true" />;
}

function Line({
  event,
  agent,
  exact,
}: {
  event: EventOut;
  agent: AgentOut | undefined;
  exact: boolean;
}) {
  return (
    <li className="flex items-start gap-3 px-4 py-2.5">
      <Actor event={event} agent={agent} />
      <p className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        {event.task_id ? (
          <Link to={`/tasks/${event.task_id}`} className="underline-offset-2 hover:underline">
            {event.message}
          </Link>
        ) : (
          event.message
        )}
      </p>
      {exact ? (
        <time
          dateTime={event.created_at}
          className="shrink-0 pt-px text-sm text-muted tabular-nums"
        >
          {clock(event.created_at)}
        </time>
      ) : (
        <Time at={event.created_at} className="shrink-0 pt-px text-sm text-muted" />
      )}
    </li>
  );
}

export function EventRows({ events, byId }: { events: EventOut[]; byId: Map<string, AgentOut> }) {
  return (
    <Rows>
      {events.map((event) => (
        <Line key={event.id} event={event} agent={byId.get(event.agent_id ?? "")} exact={false} />
      ))}
    </Rows>
  );
}

/** Events under a heading for each day. */
export function EventDays({ events, byId }: { events: EventOut[]; byId: Map<string, AgentOut> }) {
  const days: { day: string; events: EventOut[] }[] = [];
  for (const event of events) {
    const day = dayOf(event.created_at);
    if (days.at(-1)?.day !== day) days.push({ day, events: [] });
    days.at(-1)?.events.push(event);
  }
  return (
    <div className="grid gap-6">
      {days.map((group) => (
        <section key={group.day}>
          <h2 className="mb-2 font-semibold">{group.day}</h2>
          <Rows>
            {group.events.map((event) => (
              <Line key={event.id} event={event} agent={byId.get(event.agent_id ?? "")} exact />
            ))}
          </Rows>
        </section>
      ))}
    </div>
  );
}
