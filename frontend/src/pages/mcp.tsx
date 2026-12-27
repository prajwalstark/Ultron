import { PlusIcon, PuzzlePieceIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { ServerIn, ServerOut } from "../api/types";
import { count } from "../lib/format";
import { useMe } from "../lib/hooks";
import { Button } from "../ui/button";
import { Dialog } from "../ui/dialog";
import { Choice, ErrorText, Switch, TextArea, TextField } from "../ui/field";
import { Empty, Loaded, Page, Rows } from "../ui/page";
import { SecretValues, secretRows, secretValues } from "../ui/secret-values";
import { ConnectionMark } from "../ui/status";

export default function Mcp() {
  const servers = useGet("GET /mcp/servers");
  const [adding, setAdding] = useState(false);
  const add = (
    <Button look="primary" icon={PlusIcon} onClick={() => setAdding(true)}>
      Add server
    </Button>
  );
  return (
    <Page
      title="MCP servers"
      intro="The Model Context Protocol is an open standard for tools. A server can run on this machine or somewhere else."
      actions={add}
    >
      <Loaded query={servers}>
        {(all) =>
          all.length === 0 ? (
            <Empty icon={PuzzlePieceIcon} title="No server yet" action={add}>
              Add a server to see its tools. You review them and choose which teammates may use
              which tool.
            </Empty>
          ) : (
            <Rows>
              {all.map((server) => (
                <ServerRow key={server.id} server={server} />
              ))}
            </Rows>
          )
        }
      </Loaded>
      {adding && <ServerForm onClose={() => setAdding(false)} />}
    </Page>
  );
}

/** The settings of a server, without its stored secrets, for switching it on or off. */
export function asInput(server: ServerOut): ServerIn {
  const { name, transport, command, args, url, enabled, secret_names } = server;
  return {
    name,
    transport,
    command,
    args,
    url,
    enabled,
    secrets: secretValues(secretRows(secret_names)),
  };
}

function ServerRow({ server }: { server: ServerOut }) {
  const toggle = useAct("PUT /mcp/servers/{server_id}", {
    refresh: ["GET /mcp/servers", "GET /tools"],
  });
  const changed = server.tools.filter((t) => t.changed).length;
  return (
    <li className="flex items-center gap-4 px-4 py-3.5 md:px-5">
      <PuzzlePieceIcon size={24} className="shrink-0 text-muted" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <h2 className="text-base">
          <Link to={`/mcp/${server.id}`} className="font-semibold hover:underline">
            {server.name}
          </Link>
        </h2>
        <p className="truncate text-sm text-muted">
          {server.transport === "stdio" ? [server.command, ...server.args].join(" ") : server.url}
        </p>
        <div className="flex flex-wrap items-center gap-x-4 text-sm">
          {server.enabled ? <ConnectionMark status={server.status} /> : <span>Switched off</span>}
          <span className="text-muted">{count(server.tools.length, "tool")}</span>
          {changed > 0 && (
            <span className="rounded-control bg-signal px-1.5 font-medium text-on-signal">
              {count(changed, "tool")} to review
            </span>
          )}
        </div>
      </div>
      <Switch
        label={`${server.name} is on`}
        checked={toggle.isPending ? !server.enabled : server.enabled}
        onChange={(enabled) =>
          toggle.mutate({
            path: { server_id: server.id },
            body: { ...asInput(server), enabled },
          })
        }
      />
    </li>
  );
}

type Transport = ServerIn["transport"];

export function ServerForm({ server, onClose }: { server?: ServerOut; onClose: () => void }) {
  const me = useMe();
  const admin = me.role === "admin";
  const navigate = useNavigate();
  const [form, setForm] = useState({
    name: server?.name ?? "",
    transport: server?.transport ?? ((admin ? "stdio" : "http") as Transport),
    command: server?.command ?? "",
    args: (server?.args ?? []).join("\n"),
    url: server?.url ?? "",
  });
  const [secrets, setSecrets] = useState(() => secretRows(server?.secret_names ?? []));
  const refresh = ["GET /mcp/servers", "GET /mcp/servers/{server_id}", "GET /tools"] as const;
  const add = useAct("POST /mcp/servers", {
    quiet: true,
    refresh: [...refresh],
    done: (made) =>
      made.status === "error" ? "Server added, but it does not work yet" : "Server added",
    onSuccess: (made) => void navigate(`/mcp/${made.id}`),
  });
  const change = useAct("PUT /mcp/servers/{server_id}", {
    quiet: true,
    done: "Saved",
    refresh: [...refresh],
    onSuccess: onClose,
  });
  const active = server ? change : add;
  const errors = active.error instanceof ApiError ? active.error.fields : {};
  const local = form.transport === "stdio";
  const submit = () => {
    const body: ServerIn = {
      ...form,
      args: local
        ? form.args
            .split("\n")
            .map((a) => a.trim())
            .filter(Boolean)
        : [],
      secrets: secretValues(secrets),
      enabled: server?.enabled ?? true,
    };
    if (server) change.mutate({ path: { server_id: server.id }, body });
    else add.mutate({ body });
  };
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={server ? `Change ${server.name}` : "Add an MCP server"}
      onSubmit={submit}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button look="primary" type="submit" busy={active.isPending} disabled={!form.name.trim()}>
            {server ? "Save and test" : "Add and test"}
          </Button>
        </>
      }
    >
      <div className="grid gap-5">
        <TextField
          label="Name"
          maxLength={60}
          value={form.name}
          error={errors["name"]}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
        />
        <Choice<Transport>
          legend="Where does it run?"
          value={form.transport}
          onChange={(transport) => {
            setForm({ ...form, transport });
            setSecrets([]);
          }}
          options={[
            ...(admin
              ? [
                  {
                    value: "stdio" as const,
                    label: "On this machine",
                    hint: "OpenTeammate starts the program. It has the same rights as OpenTeammate itself, so add only what you trust.",
                  },
                ]
              : []),
            {
              value: "http",
              label: "At a web address",
              hint: "Streamable HTTP, the current standard.",
            },
            { value: "sse", label: "At a web address, older kind", hint: "Server-sent events." },
          ]}
        />
        {local ? (
          <>
            <TextField
              label="Command"
              placeholder="npx"
              spellCheck={false}
              value={form.command}
              error={errors["command"]}
              onChange={(event) => setForm({ ...form, command: event.target.value })}
            />
            <TextArea
              label="Arguments"
              optional
              mono
              rows={3}
              placeholder={"-y\n@modelcontextprotocol/server-everything"}
              hint="One per line."
              value={form.args}
              error={errors["args"]}
              onChange={(event) => setForm({ ...form, args: event.target.value })}
            />
          </>
        ) : (
          <TextField
            label="Address"
            type="url"
            placeholder="https://mcp.example.com/mcp"
            spellCheck={false}
            value={form.url}
            error={errors["url"]}
            onChange={(event) => setForm({ ...form, url: event.target.value })}
          />
        )}
        <SecretValues
          legend={local ? "Environment variables" : "Headers"}
          hint="For keys and tokens. Values are stored encrypted and never shown again."
          namePlaceholder={local ? "API_KEY" : "Authorization"}
          rows={secrets}
          onChange={setSecrets}
        />
        {active.error && <ErrorText>{active.error.message}</ErrorText>}
      </div>
    </Dialog>
  );
}
