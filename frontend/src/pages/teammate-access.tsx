import { CaretRightIcon, PlugsConnectedIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { useAct, useGet } from "../api/queries";
import type { AgentIn, AgentOut, GrantIn, ToolCatalog, ToolSource } from "../api/types";
import { cx } from "../lib/cx";
import { count } from "../lib/format";
import { Button, ButtonLink } from "../ui/button";
import { Check, Choice } from "../ui/field";
import { Empty, Loaded, Panel, Section, TextLink } from "../ui/page";
import { labelOf } from "../ui/schema-form";
import { RiskTag } from "../ui/status";
import { SaveBar } from "./teammate";
import { LEVELS } from "./teammates";

type Level = AgentOut["permission_level"];
type Toolset = NonNullable<AgentIn["toolsets"]>[number];
interface Basics {
  permission_level: Level;
  toolsets: Toolset[];
}

/** The level and the built-in tools. Used when adding a teammate as well. */
export function AccessFields({
  form,
  change,
}: {
  form: Basics;
  change: (part: Partial<Basics>) => void;
}) {
  const catalog = useGet("GET /tools");
  return (
    <div className="grid gap-6">
      <Choice
        legend="How independently may it work?"
        value={form.permission_level}
        onChange={(permission_level) => change({ permission_level })}
        options={(Object.keys(LEVELS) as Level[]).map((value) => ({
          value,
          label: LEVELS[value].label,
          hint: LEVELS[value].text,
        }))}
      />
      <fieldset className="grid gap-3">
        <legend className="mb-2 font-semibold">Built-in abilities</legend>
        {catalog.data?.toolsets
          .filter((t) => isToolset(t.key))
          .map((toolset) => (
            <Check
              key={toolset.key}
              label={toolset.name}
              hint={
                <>
                  {toolset.description}
                  {toolset.tools
                    .filter((t) => t.unavailable)
                    .map((t) => (
                      <span key={t.tool} className="block">
                        {labelOf(t.tool)} is not available: {t.unavailable}.
                      </span>
                    ))}
                </>
              }
              checked={form.toolsets.includes(toolset.key as Toolset)}
              onChange={(event) =>
                change({
                  toolsets: event.target.checked
                    ? [...form.toolsets, toolset.key as Toolset]
                    : form.toolsets.filter((t) => t !== toolset.key),
                })
              }
            />
          ))}
      </fieldset>
    </div>
  );
}

const CHOOSABLE: Toolset[] = ["files", "shell", "git", "web", "tasks"];
const isToolset = (key: string) => (CHOOSABLE as string[]).includes(key);

const keyOf = (g: { source: string; source_id?: string; tool: string }) =>
  JSON.stringify([g.source, g.source_id ?? "", g.tool]);

export function Access({ agent }: { agent: AgentOut }) {
  const catalog = useGet("GET /tools");
  const grants = useGet("GET /agents/{agent_id}/grants", { path: { agent_id: agent.id } });
  return (
    <Loaded query={catalog}>
      {(tools) => (
        <Loaded query={grants}>
          {(granted) => (
            <Editor agent={agent} catalog={tools} granted={granted as unknown as GrantIn[]} />
          )}
        </Loaded>
      )}
    </Loaded>
  );
}

function Editor({
  agent,
  catalog,
  granted,
}: {
  agent: AgentOut;
  catalog: ToolCatalog;
  granted: GrantIn[];
}) {
  const [basics, setBasics] = useState<Partial<Basics>>({});
  const [edited, setEdited] = useState<Map<string, GrantIn> | null>(null);
  const grants = edited ?? new Map(granted.map((g) => [keyOf(g), g]));
  const form: Basics = {
    permission_level: agent.permission_level,
    toolsets: agent.toolsets as Toolset[],
    ...basics,
  };
  const path = { agent_id: agent.id };
  const refresh = [
    "GET /agents",
    "GET /agents/{agent_id}",
    "GET /agents/{agent_id}/grants",
  ] as const;
  const saveBasics = useAct("PATCH /agents/{agent_id}", { refresh: [...refresh] });
  const saveGrants = useAct("PUT /agents/{agent_id}/grants", {
    done: "Permissions saved",
    refresh: [...refresh],
  });
  const save = async () => {
    if (Object.keys(basics).length > 0) await saveBasics.mutateAsync({ path, body: basics });
    await saveGrants.mutateAsync({ path, body: [...grants.values()] });
    setBasics({});
    setEdited(null);
  };
  const set = (changes: { grant: GrantIn; on: boolean }[]) => {
    const next = new Map(grants);
    for (const { grant, on } of changes)
      if (on) next.set(keyOf(grant), grant);
      else next.delete(keyOf(grant));
    setEdited(next);
  };
  const autonomous = form.permission_level === "autonomous";
  const push = catalog.toolsets
    .flatMap((t) => t.tools.map((tool) => ({ ...tool, toolset: t.key })))
    .filter((t) => t.risk === "send" && form.toolsets.includes(t.toolset as Toolset));
  return (
    <form
      className="grid gap-9"
      onSubmit={(event) => {
        event.preventDefault();
        void save().catch(() => undefined); // the message is on screen already
      }}
    >
      <AccessFields form={form} change={(part) => setBasics({ ...basics, ...part })} />
      {autonomous && push.length > 0 && (
        <Section title="Without asking">
          <Panel className="grid gap-3">
            {push.map((tool) => {
              const grant = { source: "builtin", source_id: "", tool: tool.tool } as const;
              const current = grants.get(keyOf(grant));
              return (
                <Check
                  key={tool.tool}
                  label={labelOf(tool.tool)}
                  hint={tool.description}
                  checked={current?.pre_authorized ?? false}
                  onChange={(event) =>
                    set([{ grant: { ...grant, pre_authorized: true }, on: event.target.checked }])
                  }
                />
              );
            })}
          </Panel>
        </Section>
      )}
      <Section title="Apps and tools">
        <p className="mb-4 max-w-[65ch] text-muted">
          {agent.name} can only use what you tick here. Passwords and keys are never shown to the
          model.
        </p>
        {catalog.sources.length === 0 ? (
          <Empty
            icon={PlugsConnectedIcon}
            title="No app is connected yet"
            action={<ButtonLink to="/integrations">Connect an app</ButtonLink>}
          >
            Connect email, calendar, code or chat apps, or add an{" "}
            <TextLink to="/mcp">MCP server</TextLink>. Their actions appear here.
          </Empty>
        ) : (
          <div className="grid gap-3">
            {catalog.sources.map((source) => (
              <Source
                key={`${source.source}-${source.source_id}`}
                source={source}
                level={form.permission_level}
                grants={grants}
                set={set}
              />
            ))}
          </div>
        )}
      </Section>
      <SaveBar
        dirty={edited !== null || Object.keys(basics).length > 0}
        busy={saveBasics.isPending || saveGrants.isPending}
        onDiscard={() => {
          setBasics({});
          setEdited(null);
        }}
      />
    </form>
  );
}

interface SourceProps {
  source: ToolSource;
  level: Level;
  grants: Map<string, GrantIn>;
  set: (changes: { grant: GrantIn; on: boolean }[]) => void;
}

function Source({ source, level, grants, set }: SourceProps) {
  const grantFor = (tool: string): GrantIn => ({
    source: source.source as GrantIn["source"],
    source_id: source.source_id,
    tool,
    pre_authorized: false,
  });
  const chosen = source.tools.filter((t) => grants.has(keyOf(grantFor(t.tool))));
  const pick = (which: (risk: string) => boolean) =>
    set(source.tools.map((t) => ({ grant: grantFor(t.tool), on: which(t.risk) })));
  return (
    <details className="group rounded-panel border bg-surface">
      <summary className="flex min-h-14 list-none items-center gap-3 px-4 py-2 [&::-webkit-details-marker]:hidden">
        <CaretRightIcon
          size={16}
          aria-hidden="true"
          className="shrink-0 text-muted transition-transform duration-100 group-open:rotate-90"
        />
        <span className="min-w-0 flex-1">
          <span className="block font-semibold">
            {source.source === "rest" ? labelOf(source.name) : source.name}
          </span>
          <span className="block truncate text-sm text-muted">
            {source.connected
              ? source.account || (source.source === "mcp" ? "MCP server" : "Custom tool")
              : "Not working right now"}
          </span>
        </span>
        <span className={cx("text-sm", chosen.length === 0 && "text-muted")}>
          {chosen.length === 0
            ? "No access"
            : `${chosen.length} of ${count(source.tools.length, "action")}`}
        </span>
      </summary>
      <div className="border-t px-4 py-4">
        {source.tools.length > 1 && (
          <div className="mb-4 flex flex-wrap gap-2">
            <Button small onClick={() => pick((risk) => risk === "read")}>
              Only reading
            </Button>
            <Button small onClick={() => pick(() => true)}>
              Everything
            </Button>
            <Button small onClick={() => pick(() => false)}>
              Nothing
            </Button>
          </div>
        )}
        <ul className="grid gap-4">
          {source.tools.map((tool) => {
            const grant = grantFor(tool.tool);
            const current = grants.get(keyOf(grant));
            const blocked = level === "read_only" && tool.risk !== "read";
            return (
              <li key={tool.tool} className="flex items-start justify-between gap-4">
                <div className="grid gap-2">
                  <Check
                    label={labelOf(tool.tool)}
                    hint={
                      <>
                        {tool.description}
                        {tool.unavailable && (
                          <span className="block text-bad">{tool.unavailable}.</span>
                        )}
                        {blocked && current && (
                          <span className="block">
                            Has no effect while this teammate is read only.
                          </span>
                        )}
                      </>
                    }
                    checked={Boolean(current)}
                    onChange={(event) => set([{ grant, on: event.target.checked }])}
                  />
                  {current && tool.risk === "send" && level === "autonomous" && (
                    <div className="pl-8">
                      <Check
                        label="Without asking me"
                        checked={current.pre_authorized ?? false}
                        onChange={(event) =>
                          set([
                            { grant: { ...grant, pre_authorized: event.target.checked }, on: true },
                          ])
                        }
                      />
                    </div>
                  )}
                </div>
                <RiskTag risk={tool.risk} />
              </li>
            );
          })}
        </ul>
      </div>
    </details>
  );
}
