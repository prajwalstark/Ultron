import { PuzzlePieceIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { useAct, useGet } from "../api/queries";
import type { AgentOut, GrantIn, McpToolOut, ServerOut } from "../api/types";
import { useAgents } from "../lib/hooks";
import { Button } from "../ui/button";
import { CallList } from "../ui/call-list";
import { Confirm, Dialog } from "../ui/dialog";
import { Check, SelectField } from "../ui/field";
import { Flag } from "../ui/flag";
import { Empty, Loaded, Loading, Page, Panel, Rows, Section, Time } from "../ui/page";
import { labelOf } from "../ui/schema-form";
import { ConnectionMark, RISK_ORDER, riskLabel, riskText } from "../ui/status";
import { asInput, ServerForm } from "./mcp";

const BACK = { to: "/mcp", label: "MCP servers" };

export default function McpServer() {
  const { id = "" } = useParams();
  const server = useGet("GET /mcp/servers/{server_id}", { path: { server_id: id } });
  if (server.data) return <Details key={id} server={server.data} />;
  return (
    <Page title="MCP server" back={BACK}>
      <Loaded query={server}>{() => null}</Loaded>
    </Page>
  );
}

function Details({ server }: { server: ServerOut }) {
  const path = { server_id: server.id };
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [sharing, setSharing] = useState(false);
  const refresh = [
    "GET /mcp/servers",
    "GET /mcp/servers/{server_id}",
    "GET /mcp/servers/{server_id}/logs",
    "GET /tools",
  ] as const;
  const test = useAct("POST /mcp/servers/{server_id}/test", {
    refresh: [...refresh],
    done: (answer) =>
      answer.status === "connected" ? "The server answers" : "The server was tested",
  });
  const toggle = useAct("PUT /mcp/servers/{server_id}", { refresh: [...refresh] });
  const remove = useAct("DELETE /mcp/servers/{server_id}", {
    done: `${server.name} was removed`,
    refresh: ["GET /mcp/servers", "GET /tools"],
    onSuccess: () => void navigate("/mcp", { replace: true }),
  });
  const logs = useGet("GET /mcp/servers/{server_id}/logs", { path });
  return (
    <Page
      title={server.name}
      back={BACK}
      intro={
        <code className="font-mono text-sm [overflow-wrap:anywhere]">
          {server.transport === "stdio" ? [server.command, ...server.args].join(" ") : server.url}
        </code>
      }
      actions={
        <>
          <Button busy={test.isPending} onClick={() => test.mutate({ path })}>
            Test connection
          </Button>
          <Button onClick={() => setEditing(true)}>Change</Button>
          <Button
            busy={toggle.isPending}
            onClick={() =>
              toggle.mutate({ path, body: { ...asInput(server), enabled: !server.enabled } })
            }
          >
            {server.enabled ? "Switch off" : "Switch on"}
          </Button>
          <Confirm
            title={`Remove ${server.name}?`}
            text="The server is stopped, its stored values are deleted and no teammate can use its tools anymore."
            action="Remove server"
            onConfirm={() => remove.mutateAsync({ path })}
          >
            {(open) => <Button onClick={open}>Remove</Button>}
          </Confirm>
        </>
      }
    >
      <div className="grid gap-9">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          {server.enabled ? <ConnectionMark status={server.status} /> : <span>Switched off</span>}
          {server.last_connected_at && (
            <span className="text-muted">
              last answered <Time at={server.last_connected_at} />
            </span>
          )}
          {server.last_error && (
            <p role="alert" className="w-full rounded-panel border border-bad bg-bad-soft p-4">
              {server.last_error}
            </p>
          )}
        </div>
        <Section
          title="Tools"
          aside={
            server.tools.length > 0 && (
              <Button small onClick={() => setSharing(true)}>
                Give tools to a teammate
              </Button>
            )
          }
        >
          {server.tools.length === 0 ? (
            <Empty icon={PuzzlePieceIcon} title="No tools found yet">
              They appear here as soon as the server answers.
            </Empty>
          ) : (
            <Rows>
              {server.tools.map((tool) => (
                <Tool key={tool.id} serverId={server.id} tool={tool} />
              ))}
            </Rows>
          )}
        </Section>
        <Section title="Recent use">
          <Loaded query={logs} rows={2}>
            {(data) => <CallList calls={data.calls} />}
          </Loaded>
        </Section>
        {server.transport === "stdio" && logs.data && (
          <Section title="Messages from the server">
            <pre className="max-h-96 overflow-auto rounded-panel border bg-inset p-4 font-mono text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">
              {logs.data.stderr || "The server has not printed anything."}
            </pre>
          </Section>
        )}
      </div>
      {editing && <ServerForm server={server} onClose={() => setEditing(false)} />}
      {sharing && <Share server={server} onClose={() => setSharing(false)} />}
    </Page>
  );
}

function Tool({ serverId, tool }: { serverId: string; tool: McpToolOut }) {
  const change = useAct("PATCH /mcp/servers/{server_id}/tools/{tool_id}", {
    refresh: ["GET /mcp/servers", "GET /mcp/servers/{server_id}", "GET /tools"],
  });
  const path = { server_id: serverId, tool_id: tool.id };
  const inputs = Object.entries(
    (tool.input_schema["properties"] ?? {}) as Record<
      string,
      { type?: string; description?: string }
    >,
  );
  const required = new Set((tool.input_schema["required"] ?? []) as string[]);
  return (
    <li className="px-4 py-4 md:px-5">
      {tool.changed && (
        <div
          role="status"
          className="mb-3 flex flex-wrap items-center gap-3 rounded-control border border-signal-line bg-signal-soft px-3 py-2"
        >
          <p className="flex-1 basis-60">
            The server changed this tool since you last looked. Teammates cannot use it until you
            have read it again.
          </p>
          <Button
            look="signal"
            small
            busy={change.isPending}
            onClick={() => change.mutate({ path, body: { reviewed: true } })}
          >
            I have read it
          </Button>
        </div>
      )}
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-72">
          <h3 className="font-semibold">{labelOf(tool.name)}</h3>
          <p className="max-w-[70ch] whitespace-pre-wrap text-muted [overflow-wrap:anywhere]">
            {tool.description || "The server gives no description."}
          </p>
          {tool.missing && (
            <p className="mt-1 text-sm text-bad">The server no longer offers this tool.</p>
          )}
        </div>
        <SelectField
          label="Reach"
          className="w-40"
          title={riskText(tool.risk)}
          disabled={change.isPending}
          value={tool.risk}
          onChange={(event) =>
            change.mutate({ path, body: { risk: event.target.value as McpToolOut["risk"] } })
          }
        >
          {RISK_ORDER.filter((r) => !["internal", "workspace"].includes(r) || r === tool.risk).map(
            (r) => (
              <option key={r} value={r}>
                {riskLabel(r)}
              </option>
            ),
          )}
        </SelectField>
      </div>
      {inputs.length > 0 && (
        <details className="mt-2">
          <summary className="min-h-8 text-sm font-medium">What it needs</summary>
          <dl className="mt-1 grid gap-2 text-sm">
            {inputs.map(([name, input]) => (
              <div key={name}>
                <dt>
                  <code className="font-mono">{name}</code>
                  <span className="text-muted">
                    {" "}
                    {input.type}
                    {required.has(name) ? "" : ", optional"}
                  </span>
                </dt>
                {input.description && <dd className="text-muted">{input.description}</dd>}
              </div>
            ))}
          </dl>
        </details>
      )}
    </li>
  );
}

function Share({ server, onClose }: { server: ServerOut; onClose: () => void }) {
  const { agents } = useAgents();
  const [agent, setAgent] = useState<AgentOut | undefined>(agents[0]);
  return (
    <Dialog
      open
      onClose={onClose}
      title="Give tools to a teammate"
      description={`Choose what a teammate may use from ${server.name}. When it has to ask first depends on the reach of the tool.`}
    >
      {agent ? (
        <div className="grid gap-5">
          <SelectField
            label="Teammate"
            value={agent.id}
            onChange={(event) => setAgent(agents.find((a) => a.id === event.target.value))}
          >
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </SelectField>
          <ShareWith key={agent.id} server={server} agent={agent} onClose={onClose} />
        </div>
      ) : (
        <p>Add a teammate first.</p>
      )}
    </Dialog>
  );
}

function ShareWith({
  server,
  agent,
  onClose,
}: {
  server: ServerOut;
  agent: AgentOut;
  onClose: () => void;
}) {
  const path = { agent_id: agent.id };
  const grants = useGet("GET /agents/{agent_id}/grants", { path });
  const [picked, setPicked] = useState<Set<string> | null>(null);
  const save = useAct("PUT /agents/{agent_id}/grants", {
    done: `${agent.name}'s tools were saved`,
    refresh: ["GET /agents/{agent_id}/grants"],
    onSuccess: onClose,
  });
  if (!grants.data) return <Loading rows={2} />;
  const isHere = (g: { source: string; source_id?: string }) =>
    g.source === "mcp" && g.source_id === server.id;
  const all = grants.data as unknown as GrantIn[];
  const chosen = picked ?? new Set(all.filter(isHere).map((g) => g.tool));
  const submit = () => {
    const before = new Map(all.filter(isHere).map((g) => [g.tool, g]));
    const here = [...chosen].map(
      (tool): GrantIn =>
        before.get(tool) ?? { source: "mcp", source_id: server.id, tool, pre_authorized: false },
    );
    save.mutate({ path, body: [...all.filter((g) => !isHere(g)), ...here] });
  };
  return (
    <>
      <Panel className="grid max-h-80 gap-3 overflow-y-auto">
        {server.tools.map((tool) => (
          <Check
            key={tool.id}
            label={`${labelOf(tool.name)} (${riskLabel(tool.risk).toLowerCase()})`}
            checked={chosen.has(tool.name)}
            onChange={(event) => {
              const next = new Set(chosen);
              if (event.target.checked) next.add(tool.name);
              else next.delete(tool.name);
              setPicked(next);
            }}
          />
        ))}
      </Panel>
      <div className="flex items-center gap-3">
        <Flag avatar={agent.avatar} size={24} />
        <Button look="primary" busy={save.isPending} disabled={!picked} onClick={submit}>
          Save for {agent.name}
        </Button>
      </div>
    </>
  );
}
