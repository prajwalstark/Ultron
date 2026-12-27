import { ArrowSquareOutIcon, PlugsIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { ConnectionOut, IntegrationOut, MethodOut } from "../api/types";
import { useMe } from "../lib/hooks";
import { Button } from "../ui/button";
import { CallList } from "../ui/call-list";
import { Confirm } from "../ui/dialog";
import { Choice, ErrorText, TextField } from "../ui/field";
import { CopyButton } from "../ui/markdown";
import { Loaded, Page, Panel, Rows, Section, TextLink, Time } from "../ui/page";
import { labelOf } from "../ui/schema-form";
import { ConnectionMark, RiskTag } from "../ui/status";
import { AppIcon } from "./integrations";

const BACK = { to: "/integrations", label: "Integrations" };

export default function Integration() {
  const { key = "" } = useParams();
  const apps = useGet("GET /integrations");
  const app = apps.data?.find((a) => a.key === key);
  if (!app)
    return (
      <Page title="Integration" back={BACK} narrow>
        <Loaded query={apps}>
          {() => <p className="text-muted">OpenTeammate does not know this app.</p>}
        </Loaded>
      </Page>
    );
  return (
    <Page
      title={app.name}
      heading={
        <span className="flex items-center gap-3">
          <AppIcon app={app.key} size={32} />
          {app.name}
        </span>
      }
      intro={app.blurb}
      back={BACK}
      narrow
    >
      <div className="grid gap-9">
        {app.connections.length > 0 && (
          <Section title={app.connections.length === 1 ? "Account" : "Accounts"}>
            <div className="grid gap-3">
              {app.connections.map((connection) => (
                <Account key={connection.id} app={app} connection={connection} />
              ))}
              <p className="text-muted">
                A teammate can use this only after you allow it, under{" "}
                <TextLink to="/teammates">Teammates</TextLink>, Permissions.
              </p>
            </div>
          </Section>
        )}
        <Connect key={app.key} app={app} />
        <Section title="What teammates can do with it">
          <Rows>
            {app.actions.map((action) => (
              <li key={action.name} className="flex items-start justify-between gap-4 px-4 py-3">
                <div className="min-w-0">
                  <p className="font-medium">{labelOf(action.name)}</p>
                  <p className="text-sm text-muted">{action.description}</p>
                </div>
                <RiskTag risk={action.risk} />
              </li>
            ))}
          </Rows>
          {app.trigger && (
            <p className="mt-3 text-muted">
              It can also start tasks by itself.{" "}
              <TextLink to={`/automations/new?when=${app.trigger}`}>Add an automation</TextLink>
            </p>
          )}
        </Section>
        {app.connections.map((connection) => (
          <Section
            key={connection.id}
            title={
              app.connections.length === 1 ? "Recent use" : `Recent use of ${connection.account}`
            }
          >
            <Calls id={connection.id} />
          </Section>
        ))}
      </div>
    </Page>
  );
}

function Calls({ id }: { id: string }) {
  const calls = useGet("GET /connections/{connection_id}/calls", { path: { connection_id: id } });
  return (
    <Loaded query={calls} rows={2}>
      {(all) => <CallList calls={all} />}
    </Loaded>
  );
}

function Account({ app, connection }: { app: IntegrationOut; connection: ConnectionOut }) {
  const path = { connection_id: connection.id };
  const test = useAct("POST /connections/{connection_id}/test", {
    refresh: ["GET /integrations"],
    done: (answer) =>
      answer.status === "connected" ? `${app.name} works` : `${app.name} was tested`,
  });
  const remove = useAct("DELETE /connections/{connection_id}", {
    done: `${app.name} was disconnected`,
    refresh: ["GET /integrations", "GET /tools", "GET /overview"],
  });
  return (
    <Panel className="flex flex-wrap items-center gap-4">
      <div className="min-w-0 flex-1 basis-60">
        <p className="font-semibold [overflow-wrap:anywhere]">{connection.account || app.name}</p>
        <div className="flex flex-wrap items-center gap-x-3 text-sm text-muted">
          <ConnectionMark status={connection.status} />
          {connection.last_checked_at && (
            <span>
              checked <Time at={connection.last_checked_at} />
            </span>
          )}
        </div>
        {connection.last_error && <p className="mt-1 text-sm text-bad">{connection.last_error}</p>}
      </div>
      <div className="flex gap-2">
        <Button busy={test.isPending} onClick={() => test.mutate({ path })}>
          Test connection
        </Button>
        <Confirm
          title={`Disconnect ${connection.account || app.name}?`}
          text="The stored credentials are deleted and no teammate can use this account anymore. Automations that depend on it stop."
          action="Disconnect"
          onConfirm={() => remove.mutateAsync({ path })}
        >
          {(open) => <Button onClick={open}>Disconnect</Button>}
        </Confirm>
      </div>
    </Panel>
  );
}

function Connect({ app }: { app: IntegrationOut }) {
  const [kind, setKind] = useState(app.methods[0]?.kind ?? "token");
  const [open, setOpen] = useState(app.connections.length === 0);
  const method = app.methods.find((m) => m.kind === kind);
  if (!open)
    return (
      <div>
        <Button icon={PlugsIcon} onClick={() => setOpen(true)}>
          Connect another account
        </Button>
      </div>
    );
  return (
    <Section title={`Connect ${app.name}`}>
      <Panel className="grid gap-5">
        {app.methods.length > 1 && (
          <Choice
            legend="How do you want to sign in?"
            value={kind}
            onChange={setKind}
            options={app.methods.map((m) => ({ value: m.kind, label: m.label }))}
          />
        )}
        {method?.kind === "oauth2" ? (
          <OAuth app={app} method={method} />
        ) : (
          method && (
            <Credentials
              key={method.kind}
              app={app}
              method={method}
              onDone={() => setOpen(false)}
            />
          )
        )}
      </Panel>
    </Section>
  );
}

function Guide({ method }: { method: MethodOut }) {
  if (method.guide.length === 0) return null;
  return (
    <div className="grid gap-2">
      <ol className="grid max-w-[65ch] list-decimal gap-1.5 pl-5">
        {method.guide.map((step) => (
          <li key={step} className="pl-1">
            {step}
          </li>
        ))}
      </ol>
      {method.console_url && (
        <a
          href={method.console_url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 justify-self-start font-medium text-accent underline underline-offset-2 hover:no-underline"
        >
          Open {new URL(method.console_url).hostname}
          <ArrowSquareOutIcon size={16} aria-label="(opens in a new tab)" />
        </a>
      )}
    </div>
  );
}

function Credentials({
  app,
  method,
  onDone,
}: {
  app: IntegrationOut;
  method: MethodOut;
  onDone: () => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(method.fields.map((f) => [f.key, f.default])),
  );
  const connect = useAct("POST /integrations/{key}/connect", {
    quiet: true,
    done: (made) => `Connected ${made.account || app.name}. Now choose which teammates may use it.`,
    refresh: ["GET /integrations", "GET /tools", "GET /overview"],
    onSuccess: onDone,
  });
  const errors = connect.error instanceof ApiError ? connect.error.fields : {};
  return (
    <>
      <Guide method={method} />
      <form
        noValidate
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          connect.mutate({
            path: { key: app.key },
            body: { method: method.kind as "token" | "password", fields: values },
          });
        }}
      >
        {method.fields.map((field) => {
          const shared = {
            label: field.label,
            hint: field.help,
            optional: !field.required,
            error: errors[field.key] ?? errors[`fields.${field.key}`],
            value: values[field.key] ?? "",
            onChange: (event: { target: { value: string } }) =>
              setValues({ ...values, [field.key]: event.target.value }),
          };
          return (
            <TextField
              key={field.key}
              {...shared}
              type={field.secret ? "password" : "text"}
              autoComplete={field.secret ? "new-password" : "off"}
              spellCheck={false}
              placeholder={field.placeholder}
            />
          );
        })}
        {connect.error && <ErrorText>{connect.error.message}</ErrorText>}
        <div className="flex flex-wrap items-center gap-3">
          <Button look="primary" type="submit" busy={connect.isPending}>
            Test and connect
          </Button>
          <p className="text-sm text-muted">Stored encrypted. Teammates never see it.</p>
        </div>
      </form>
    </>
  );
}

function OAuth({ app, method }: { app: IntegrationOut; method: MethodOut }) {
  const me = useMe();
  const start = useAct("POST /integrations/{key}/oauth/start", {
    onSuccess: ({ url }) => window.location.assign(url),
  });
  const remove = useAct("DELETE /integrations/{key}/oauth-app", {
    done: "Client ID and secret removed",
    refresh: ["GET /integrations"],
  });
  if (!method.ready)
    return me.role === "admin" ? (
      <OAuthApp app={app} method={method} />
    ) : (
      <p>
        An administrator has to prepare sign-in with {app.name} once, on this page. After that you
        can connect your own account here.
      </p>
    );
  return (
    <div className="grid gap-4">
      <p className="max-w-[65ch]">
        {app.name} opens and asks you to allow access. You return here afterwards, and can
        disconnect at any time.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          look="primary"
          busy={start.isPending || start.isSuccess}
          onClick={() => start.mutate({ path: { key: app.key } })}
        >
          Continue to {app.name}
        </Button>
        {me.role === "admin" && (
          <Confirm
            title="Remove the client ID and secret?"
            text={`Nobody can sign in with ${app.name} until you enter them again. Connected accounts stop working when their access has to be renewed.`}
            action="Remove"
            onConfirm={() => remove.mutateAsync({ path: { key: app.key } })}
          >
            {(open) => <Button onClick={open}>Change client ID</Button>}
          </Confirm>
        )}
      </div>
      {method.scopes.length > 0 && (
        <details>
          <summary className="min-h-8 font-medium">Access it asks for</summary>
          <ul className="mt-1 grid gap-1 font-mono text-sm [overflow-wrap:anywhere]">
            {method.scopes.map((scope) => (
              <li key={scope}>{scope}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

/** One-time setup by the administrator: this installation needs its own OAuth client. */
function OAuthApp({ app, method }: { app: IntegrationOut; method: MethodOut }) {
  const system = useGet("GET /system");
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const save = useAct("PUT /integrations/{key}/oauth-app", {
    quiet: true,
    done: `Saved. You can sign in with ${app.name} now.`,
    refresh: ["GET /integrations"],
  });
  const errors = save.error instanceof ApiError ? save.error.fields : {};
  const address = system.data?.oauth_redirect_uri;
  return (
    <>
      <div>
        <h3 className="font-semibold">Set up sign-in once</h3>
        <p className="mt-1 max-w-[65ch] text-muted">
          OpenTeammate runs on your own server, so {app.name} needs to know this installation. It is
          free and takes a few minutes.
        </p>
      </div>
      <Guide method={method} />
      {address && (
        <div className="rounded-control bg-inset px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold">Redirect address</span>
            <CopyButton text={address} />
          </div>
          <code className="font-mono text-sm [overflow-wrap:anywhere]">{address}</code>
        </div>
      )}
      <form
        noValidate
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({
            path: { key: app.key },
            body: { client_id: id.trim(), client_secret: secret.trim() },
          });
        }}
      >
        <TextField
          label="Client ID"
          autoComplete="off"
          spellCheck={false}
          value={id}
          error={errors["client_id"]}
          onChange={(event) => setId(event.target.value)}
        />
        <TextField
          label="Client secret"
          type="password"
          autoComplete="new-password"
          value={secret}
          error={errors["client_secret"]}
          onChange={(event) => setSecret(event.target.value)}
        />
        {save.error && <ErrorText>{save.error.message}</ErrorText>}
        <div>
          <Button
            look="primary"
            type="submit"
            busy={save.isPending}
            disabled={!id.trim() || !secret.trim()}
          >
            Save
          </Button>
        </div>
      </form>
    </>
  );
}
