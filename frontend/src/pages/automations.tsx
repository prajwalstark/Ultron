import {
  ArrowsClockwiseIcon,
  CalendarBlankIcon,
  EnvelopeSimpleIcon,
  GithubLogoIcon,
  type Icon,
  LightningIcon,
  LinkIcon,
  PlusIcon,
} from "@phosphor-icons/react";
import { Link } from "react-router";
import { useAct, useGet } from "../api/queries";
import type { AutomationOut } from "../api/types";
import { count, dateTime, describeTrigger } from "../lib/format";
import { useAgents } from "../lib/hooks";
import { ButtonLink } from "../ui/button";
import { Switch } from "../ui/field";
import { Empty, Loaded, Page, Rows, Time } from "../ui/page";

export const KINDS: Record<AutomationOut["kind"], { label: string; text: string; icon: Icon }> = {
  schedule: {
    label: "On a schedule",
    text: "Every morning, every Friday, on the first of the month or at one moment.",
    icon: CalendarBlankIcon,
  },
  email: {
    label: "When an email arrives",
    text: "Any new email, or only from someone, about something, or marked important.",
    icon: EnvelopeSimpleIcon,
  },
  github: {
    label: "When something happens on GitHub",
    text: "A new issue or pull request, a review request, a failed CI run or a push.",
    icon: GithubLogoIcon,
  },
  webhook: {
    label: "When a web address is called",
    text: "Any program that can send a web request can start the task.",
    icon: LinkIcon,
  },
  internal: {
    label: "When something happens here",
    text: "A task is created, completed or fails, or a teammate asks for approval.",
    icon: ArrowsClockwiseIcon,
  },
};

export default function Automations() {
  const automations = useGet("GET /automations");
  const { byId } = useAgents();
  const add = (
    <ButtonLink to="/automations/new" look="primary" icon={PlusIcon}>
      Add automation
    </ButtonLink>
  );
  return (
    <Page
      title="Automations"
      intro="An automation gives a teammate a task by itself. The same permissions and approvals apply."
      actions={add}
    >
      <Loaded query={automations}>
        {(all) =>
          all.length === 0 ? (
            <Empty icon={LightningIcon} title="No automations yet" action={add}>
              For example: every weekday at 08:00, summarize my unread email.
            </Empty>
          ) : (
            <Rows>
              {all.map((automation) => (
                <Row
                  key={automation.id}
                  automation={automation}
                  agent={byId.get(automation.agent_id ?? "")?.name}
                />
              ))}
            </Rows>
          )
        }
      </Loaded>
    </Page>
  );
}

function Row({ automation, agent }: { automation: AutomationOut; agent: string | undefined }) {
  const toggle = useAct("PATCH /automations/{automation_id}", {
    refresh: ["GET /automations", "GET /overview"],
  });
  const kind = KINDS[automation.kind];
  return (
    <li className="flex items-center gap-4 px-4 py-3.5 md:px-5">
      <kind.icon size={24} className="shrink-0 text-muted" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <h2 className="text-base">
          <Link to={`/automations/${automation.id}`} className="font-semibold hover:underline">
            {automation.name}
          </Link>
        </h2>
        <p>
          {describeTrigger(automation)}
          <span className="text-muted">
            {agent ? `, for ${agent}` : ", but nobody is assigned to it"}
          </span>
        </p>
        {automation.last_error ? (
          <p className="text-sm text-bad">{automation.last_error}</p>
        ) : (
          <p className="text-sm text-muted">
            {automation.enabled && automation.next_run_at
              ? `Next: ${dateTime(automation.next_run_at)}. `
              : ""}
            {automation.last_run_at ? (
              <>
                Ran {count(automation.run_count, "time")}, last <Time at={automation.last_run_at} />
              </>
            ) : (
              "Has not run yet"
            )}
          </p>
        )}
      </div>
      <Switch
        label={`${automation.name} is on`}
        checked={toggle.isPending ? !automation.enabled : automation.enabled}
        onChange={(enabled) =>
          toggle.mutate({ path: { automation_id: automation.id }, body: { enabled } })
        }
      />
    </li>
  );
}
