import {
  CalendarDotsIcon,
  DiscordLogoIcon,
  EnvelopeSimpleIcon,
  GithubLogoIcon,
  GitlabLogoIcon,
  GoogleLogoIcon,
  type Icon,
  KanbanIcon,
  LineSegmentsIcon,
  MicrosoftOutlookLogoIcon,
  MicrosoftTeamsLogoIcon,
  NotionLogoIcon,
  PlugIcon,
  PlusIcon,
  SlackLogoIcon,
  TelegramLogoIcon,
} from "@phosphor-icons/react";
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";
import { useGet } from "../api/queries";
import type { IntegrationOut } from "../api/types";
import { count } from "../lib/format";
import { ButtonLink } from "../ui/button";
import { Loaded, Page, Rows, Section, TextLink } from "../ui/page";
import { labelOf } from "../ui/schema-form";
import { ConnectionMark, RiskTag } from "../ui/status";
import { toast } from "../ui/toast";

const ICONS: Record<string, Icon> = {
  gmail: GoogleLogoIcon,
  google_calendar: CalendarDotsIcon,
  outlook: MicrosoftOutlookLogoIcon,
  email: EnvelopeSimpleIcon,
  microsoft_teams: MicrosoftTeamsLogoIcon,
  slack: SlackLogoIcon,
  discord: DiscordLogoIcon,
  telegram: TelegramLogoIcon,
  github: GithubLogoIcon,
  gitlab: GitlabLogoIcon,
  jira: KanbanIcon,
  linear: LineSegmentsIcon,
  notion: NotionLogoIcon,
};

export function AppIcon({ app, size = 24 }: { app: string; size?: number }) {
  const Mark = ICONS[app] ?? PlugIcon;
  return <Mark size={size} aria-hidden="true" className="shrink-0" />;
}

export default function Integrations() {
  const apps = useGet("GET /integrations");
  const tools = useGet("GET /rest-tools");
  const [params, setParams] = useSearchParams();
  const error = params.get("error");
  const connected = params.get("connected");
  const name = apps.data?.find((a) => a.key === connected)?.name;
  useEffect(() => {
    if (!name) return;
    toast.ok(`${name} is connected. Now choose which teammates may use it.`);
    setParams({}, { replace: true });
  }, [name, setParams]);
  return (
    <Page
      title="Integrations"
      intro="Connect the apps your teammates may work in. You decide per teammate which actions are allowed."
    >
      {error && (
        <p role="alert" className="mb-6 rounded-panel border border-bad bg-bad-soft p-4">
          The app was not connected. {error}
        </p>
      )}
      <Loaded query={apps} rows={6}>
        {(all) => {
          const mine = all.filter((a) => a.connections.length > 0);
          const rest = all.filter((a) => a.connections.length === 0);
          const categories = [...new Set(rest.map((a) => a.category))];
          return (
            <div className="grid gap-9">
              {mine.length > 0 && (
                <Section title="Connected">
                  <Rows>
                    {mine.map((app) => (
                      <AppRow key={app.key} app={app} />
                    ))}
                  </Rows>
                </Section>
              )}
              <div className="grid gap-x-10 gap-y-9 lg:grid-cols-2">
                {categories.map((category) => (
                  <Section key={category} title={category}>
                    <Rows>
                      {rest
                        .filter((a) => a.category === category)
                        .map((app) => (
                          <AppRow key={app.key} app={app} />
                        ))}
                    </Rows>
                  </Section>
                ))}
              </div>
            </div>
          );
        }}
      </Loaded>
      <Section
        title="Your own tools"
        className="mt-9"
        aside={
          <ButtonLink to="/integrations/tools/new" small icon={PlusIcon}>
            Add a tool
          </ButtonLink>
        }
      >
        <Loaded query={tools} rows={1}>
          {(all) =>
            all.length === 0 ? (
              <p className="max-w-[65ch] border-t pt-3 text-muted">
                Any web API can become a tool: enter its address and what it needs. For a larger set
                of tools, add an <TextLink to="/mcp">MCP server</TextLink>.
              </p>
            ) : (
              <Rows>
                {all.map((tool) => (
                  <li
                    key={tool.id}
                    className="relative flex items-center gap-4 px-4 py-3 hover:bg-hover"
                  >
                    <PlugIcon size={24} aria-hidden="true" className="shrink-0" />
                    <div className="min-w-0 flex-1">
                      <Link
                        to={`/integrations/tools/${tool.id}`}
                        className="font-semibold after:absolute after:inset-0"
                      >
                        {labelOf(tool.name)}
                      </Link>
                      <p className="truncate text-sm text-muted">{tool.description}</p>
                    </div>
                    <RiskTag risk={tool.risk} />
                  </li>
                ))}
              </Rows>
            )
          }
        </Loaded>
      </Section>
    </Page>
  );
}

function AppRow({ app }: { app: IntegrationOut }) {
  const [first] = app.connections;
  return (
    <li className="relative flex items-center gap-4 px-4 py-3 hover:bg-hover">
      <AppIcon app={app.key} />
      <div className="min-w-0 flex-1">
        <Link
          to={`/integrations/${app.key}`}
          className="font-semibold after:absolute after:inset-0"
        >
          {app.name}
        </Link>
        <p className="line-clamp-2 text-sm text-muted">
          {first
            ? app.connections.length === 1
              ? first.account
              : count(app.connections.length, "account")
            : app.blurb}
        </p>
      </div>
      {first ? (
        <ConnectionMark
          status={app.connections.find((c) => c.status === "error")?.status ?? first.status}
        />
      ) : (
        <span className="text-sm font-medium text-accent">Connect</span>
      )}
    </li>
  );
}
