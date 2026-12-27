import { DownloadSimpleIcon, PlusIcon } from "@phosphor-icons/react";
import { type ReactNode, useState } from "react";
import { Navigate, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { UserOut } from "../api/types";
import { dateTime, deviceName } from "../lib/format";
import { useMe } from "../lib/hooks";
import { type Theme, useTheme } from "../lib/theme";
import { Button, buttonClass } from "../ui/button";
import { Confirm, Dialog } from "../ui/dialog";
import { Choice, ErrorText, SelectField, TextField } from "../ui/field";
import { CopyButton } from "../ui/markdown";
import { hasNotes, MemoryEditor } from "../ui/memory-editor";
import { Loaded, Page, Panel, Rows, Section, TabLinks, TextLink, Time } from "../ui/page";
import { Models } from "./settings-models";
import { Projects } from "./settings-projects";

interface Tab {
  key: string;
  label: string;
  admin?: boolean;
  view: () => ReactNode;
}

const TABS: Tab[] = [
  { key: "account", label: "You and this device", view: You },
  { key: "models", label: "Models", view: Models },
  { key: "projects", label: "Projects", view: Projects },
  { key: "memory", label: "Memory", view: Memory },
  { key: "security", label: "Security", view: Security },
  { key: "people", label: "People", admin: true, view: People },
  { key: "system", label: "System", view: System },
];

export default function Settings() {
  const { tab } = useParams();
  const me = useMe();
  const tabs = TABS.filter((t) => !t.admin || me.role === "admin");
  const current = tabs.find((t) => t.key === tab);
  if (!current) return <Navigate to="/settings/account" replace />;
  const View = current.view;
  return (
    <Page title={`${current.label}, settings`} heading="Settings" narrow>
      <TabLinks
        label="Settings"
        items={tabs.map((t) => ({
          to: `/settings/${t.key}`,
          label: t.label,
          current: t === current,
        }))}
      />
      <View />
    </Page>
  );
}

// --- You and this device ----------------------------------------------------------------------

function You() {
  const { theme, setTheme } = useTheme();
  return (
    <div className="grid gap-9">
      <Profile />
      <Section title="Appearance">
        <Choice<Theme>
          legend="On this device"
          inline
          value={theme}
          onChange={setTheme}
          options={[
            { value: "system", label: "Like the system" },
            { value: "light", label: "Light" },
            { value: "dark", label: "Dark" },
          ]}
        />
      </Section>
      <DeviceNotifications />
    </div>
  );
}

function Profile() {
  const me = useMe();
  const [form, setForm] = useState({ name: me.name, timezone: me.timezone });
  const save = useAct("PATCH /auth/me", {
    quiet: true,
    done: "Saved",
    refresh: ["GET /auth/state"],
  });
  const errors = save.error instanceof ApiError ? save.error.fields : {};
  const zones = Intl.supportedValuesOf("timeZone");
  if (!zones.includes(form.timezone)) zones.unshift(form.timezone);
  const changed = form.name !== me.name || form.timezone !== me.timezone;
  return (
    <Section title="Profile">
      <form
        noValidate
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ body: form });
        }}
      >
        <div className="grid gap-5 sm:grid-cols-2">
          <TextField
            label="Name"
            autoComplete="name"
            hint="Teammates call you this."
            value={form.name}
            error={errors["name"]}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <SelectField
            label="Time zone"
            hint="For schedules, and so teammates know what today is."
            value={form.timezone}
            error={errors["timezone"]}
            onChange={(event) => setForm({ ...form, timezone: event.target.value })}
          >
            {zones.map((zone) => (
              <option key={zone} value={zone}>
                {zone.replace(/_/g, " ")}
              </option>
            ))}
          </SelectField>
        </div>
        <p className="text-muted">You sign in as {me.email}.</p>
        {save.error && <ErrorText>{save.error.message}</ErrorText>}
        <div>
          <Button look="primary" type="submit" busy={save.isPending} disabled={!changed}>
            Save profile
          </Button>
        </div>
      </form>
    </Section>
  );
}

function DeviceNotifications() {
  const supported = "Notification" in window;
  const [permission, setPermission] = useState(supported ? Notification.permission : "denied");
  return (
    <Section title="Notifications">
      <div className="grid justify-items-start gap-3">
        <p className="max-w-[65ch] text-muted">
          While OpenTeammate is open in the background, this device can tell you when a teammate
          needs you or finishes something. To get this on a phone, add OpenTeammate to the home
          screen.
        </p>
        {!supported ? (
          <p>This browser cannot show notifications here. They need a secure (https) address.</p>
        ) : permission === "granted" ? (
          <p className="font-medium text-ok">Notifications are on for this device.</p>
        ) : permission === "denied" ? (
          <p>
            Notifications are blocked. You can allow them in the browser's settings for this site.
          </p>
        ) : (
          <Button onClick={() => void Notification.requestPermission().then(setPermission)}>
            Turn on notifications
          </Button>
        )}
      </div>
    </Section>
  );
}

// --- Memory -----------------------------------------------------------------------------------

function Memory() {
  const memory = useGet("GET /memory");
  return (
    <Loaded query={memory}>
      {(files) => {
        const about = files.filter((f) => f.file === "USER.md");
        const projects = files.filter((f) => f.file === "PROJECT.md");
        const agents = files.filter((f) => f.file === "MEMORY.md");
        return (
          <div className="grid gap-9">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="max-w-[60ch] text-muted">
                Memory is plain text that you can read, change and take with you. Passwords and keys
                do not belong in it.
              </p>
              <a href="/api/memory/export" download className={buttonClass("outline")}>
                <DownloadSimpleIcon size={18} aria-hidden="true" />
                Export everything
              </a>
            </div>
            {about.map((file) => (
              <MemoryEditor key={file.owner_id} file={file} />
            ))}
            {projects.length > 0 && (
              <Section title="Projects">
                <div className="grid gap-4">
                  {projects.map((file) => (
                    <MemoryEditor key={file.owner_id} file={file} title={file.owner_name} />
                  ))}
                </div>
              </Section>
            )}
            {agents.length > 0 && (
              <Section title="What each teammate has learned">
                <Rows>
                  {agents.map((file) => (
                    <li
                      key={file.owner_id}
                      className="flex items-center justify-between gap-4 px-4 py-3"
                    >
                      <TextLink to={`/teammates/${file.owner_id}/memory`}>
                        {file.owner_name}
                      </TextLink>
                      <span className="text-sm text-muted">
                        {hasNotes(file.content)
                          ? `${file.size.toLocaleString()} characters`
                          : "Nothing yet"}
                      </span>
                    </li>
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

// --- Security ---------------------------------------------------------------------------------

function Security() {
  return (
    <div className="grid gap-9">
      <Password />
      <Sessions />
    </div>
  );
}

function Password() {
  const [form, setForm] = useState({ current_password: "", new_password: "" });
  const save = useAct("POST /auth/password", {
    quiet: true,
    done: "Password changed. Other devices were signed out.",
    refresh: ["GET /auth/sessions"],
    onSuccess: () => setForm({ current_password: "", new_password: "" }),
  });
  const errors = save.error instanceof ApiError ? save.error.fields : {};
  return (
    <Section title="Password">
      <form
        noValidate
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ body: form });
        }}
      >
        <div className="grid gap-5 sm:grid-cols-2">
          <TextField
            label="Current password"
            type="password"
            autoComplete="current-password"
            value={form.current_password}
            error={errors["current_password"]}
            onChange={(event) => setForm({ ...form, current_password: event.target.value })}
          />
          <TextField
            label="New password"
            type="password"
            autoComplete="new-password"
            hint="At least 10 characters."
            value={form.new_password}
            error={errors["new_password"]}
            onChange={(event) => setForm({ ...form, new_password: event.target.value })}
          />
        </div>
        {save.error && <ErrorText>{save.error.message}</ErrorText>}
        <div>
          <Button
            look="primary"
            type="submit"
            busy={save.isPending}
            disabled={!form.current_password || !form.new_password}
          >
            Change password
          </Button>
        </div>
      </form>
    </Section>
  );
}

function Sessions() {
  const sessions = useGet("GET /auth/sessions");
  const end = useAct("DELETE /auth/sessions/{session_id}", { refresh: ["GET /auth/sessions"] });
  const [adding, setAdding] = useState(false);
  return (
    <Loaded query={sessions}>
      {(all) => {
        const devices = all.filter((s) => s.kind !== "api");
        const tokens = all.filter((s) => s.kind === "api");
        return (
          <>
            <Section title="Signed-in devices">
              <Rows>
                {devices.map((session) => (
                  <li
                    key={session.id}
                    className="flex items-center justify-between gap-4 px-4 py-3"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-medium">{deviceName(session.label)}</p>
                      <p className="text-sm text-muted">
                        {session.current ? (
                          "This device"
                        ) : (
                          <>
                            Last used <Time at={session.last_seen_at} />
                          </>
                        )}
                      </p>
                    </div>
                    {!session.current && (
                      <Button
                        small
                        onClick={() => end.mutate({ path: { session_id: session.id } })}
                      >
                        Sign out
                      </Button>
                    )}
                  </li>
                ))}
              </Rows>
            </Section>
            <Section
              title="API tokens"
              aside={
                <Button small icon={PlusIcon} onClick={() => setAdding(true)}>
                  Create token
                </Button>
              }
            >
              {tokens.length === 0 ? (
                <p className="max-w-[65ch] border-t pt-3 text-muted">
                  With a token, your own scripts can use the API. A token can do what you can do,
                  except approve actions.
                </p>
              ) : (
                <Rows>
                  {tokens.map((token) => (
                    <li
                      key={token.id}
                      className="flex items-center justify-between gap-4 px-4 py-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate font-medium">{token.label}</p>
                        <p className="text-sm text-muted">
                          Valid until {dateTime(token.expires_at)}
                        </p>
                      </div>
                      <Button small onClick={() => end.mutate({ path: { session_id: token.id } })}>
                        Revoke
                      </Button>
                    </li>
                  ))}
                </Rows>
              )}
            </Section>
            {adding && <NewToken onClose={() => setAdding(false)} />}
          </>
        );
      }}
    </Loaded>
  );
}

function NewToken({ onClose }: { onClose: () => void }) {
  const [label, setLabel] = useState("");
  const [days, setDays] = useState("90");
  const create = useAct("POST /auth/tokens", { quiet: true, refresh: ["GET /auth/sessions"] });
  const token = create.data?.token;
  return (
    <Dialog
      open
      onClose={onClose}
      title={token ? "Copy your token now" : "Create an API token"}
      description={
        token
          ? "It is not shown again. Anyone who has it can use OpenTeammate in your name."
          : undefined
      }
      onSubmit={token ? undefined : () => create.mutate({ body: { label, days: Number(days) } })}
      footer={
        token ? (
          <Button look="primary" onClick={onClose}>
            Done
          </Button>
        ) : (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button look="primary" type="submit" busy={create.isPending} disabled={!label.trim()}>
              Create token
            </Button>
          </>
        )
      }
    >
      {token ? (
        <div className="grid gap-2 rounded-control bg-inset p-3">
          <code className="font-mono text-sm [overflow-wrap:anywhere]">{token}</code>
          <CopyButton text={token} />
        </div>
      ) : (
        <div className="grid gap-5">
          <TextField
            label="What is it for?"
            maxLength={100}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
          />
          <SelectField label="Valid for" value={days} onChange={(e) => setDays(e.target.value)}>
            <option value="7">7 days</option>
            <option value="30">30 days</option>
            <option value="90">90 days</option>
            <option value="365">One year</option>
          </SelectField>
          {create.error && <ErrorText>{create.error.message}</ErrorText>}
        </div>
      )}
    </Dialog>
  );
}

// --- People -----------------------------------------------------------------------------------

function People() {
  const users = useGet("GET /auth/users");
  const [adding, setAdding] = useState(false);
  return (
    <Section
      title="People"
      aside={
        <Button small icon={PlusIcon} onClick={() => setAdding(true)}>
          Add a person
        </Button>
      }
    >
      <p className="mb-4 max-w-[65ch] text-muted">
        Everyone has their own teammates, chats, connections and memory. Administrators cannot read
        them; they manage accounts, shared models and sign-in for apps.
      </p>
      <Loaded query={users}>
        {(all) => (
          <Rows>
            {all.map((user) => (
              <Person key={user.id} user={user} />
            ))}
          </Rows>
        )}
      </Loaded>
      {adding && <NewPerson onClose={() => setAdding(false)} />}
    </Section>
  );
}

function Person({ user }: { user: UserOut }) {
  const me = useMe();
  const [resetting, setResetting] = useState(false);
  const change = useAct("PATCH /auth/users/{user_id}", { refresh: ["GET /auth/users"] });
  const path = { user_id: user.id };
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3">
      <div className="min-w-0 flex-1 basis-56">
        <p className="font-medium">
          {user.name}
          {user.id === me.id && <span className="font-normal text-muted"> (you)</span>}
        </p>
        <p className="truncate text-sm text-muted">{user.email}</p>
      </div>
      <p className="text-sm">
        {user.is_active ? (user.role === "admin" ? "Administrator" : "Member") : "Deactivated"}
      </p>
      {user.id !== me.id && (
        <div className="flex flex-wrap gap-2">
          <Button
            small
            onClick={() =>
              change.mutate({ path, body: { role: user.role === "admin" ? "member" : "admin" } })
            }
          >
            {user.role === "admin" ? "Make member" : "Make administrator"}
          </Button>
          <Button small onClick={() => setResetting(true)}>
            New password
          </Button>
          {user.is_active ? (
            <Confirm
              title={`Deactivate ${user.name}?`}
              text="They are signed out everywhere and their teammates stop working. Nothing is deleted; you can activate the account again."
              action="Deactivate"
              onConfirm={() => change.mutateAsync({ path, body: { is_active: false } })}
            >
              {(open) => (
                <Button small onClick={open}>
                  Deactivate
                </Button>
              )}
            </Confirm>
          ) : (
            <Button small onClick={() => change.mutate({ path, body: { is_active: true } })}>
              Activate
            </Button>
          )}
        </div>
      )}
      {resetting && <ResetPassword user={user} onClose={() => setResetting(false)} />}
    </li>
  );
}

function ResetPassword({ user, onClose }: { user: UserOut; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const save = useAct("PATCH /auth/users/{user_id}", {
    quiet: true,
    done: `${user.name} can sign in with the new password`,
    onSuccess: onClose,
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={`New password for ${user.name}`}
      description="They are signed out everywhere. Tell them the password in a safe way."
      onSubmit={() => save.mutate({ path: { user_id: user.id }, body: { password } })}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button look="primary" type="submit" busy={save.isPending} disabled={!password}>
            Set password
          </Button>
        </>
      }
    >
      <TextField
        label="New password"
        type="password"
        autoComplete="new-password"
        hint="At least 10 characters."
        value={password}
        error={save.error?.message}
        onChange={(event) => setPassword(event.target.value)}
      />
    </Dialog>
  );
}

function NewPerson({ onClose }: { onClose: () => void }) {
  const [form, setForm] = useState({
    name: "",
    email: "",
    password: "",
    role: "member" as "admin" | "member",
  });
  const add = useAct("POST /auth/users", {
    quiet: true,
    done: (made) => `${made.name} can sign in now`,
    refresh: ["GET /auth/users"],
    onSuccess: onClose,
  });
  const errors = add.error instanceof ApiError ? add.error.fields : {};
  const bind = (name: "name" | "email" | "password") => ({
    value: form[name],
    error: errors[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title="Add a person"
      onSubmit={() => add.mutate({ body: form })}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button look="primary" type="submit" busy={add.isPending}>
            Add person
          </Button>
        </>
      }
    >
      <div className="grid gap-5">
        <TextField label="Name" autoComplete="off" {...bind("name")} />
        <TextField label="Email address" type="email" autoComplete="off" {...bind("email")} />
        <TextField
          label="First password"
          type="password"
          autoComplete="new-password"
          hint="At least 10 characters. They can change it under Security."
          {...bind("password")}
        />
        <SelectField
          label="Role"
          value={form.role}
          onChange={(event) => setForm({ ...form, role: event.target.value as "admin" | "member" })}
        >
          <option value="member">Member</option>
          <option value="admin">Administrator</option>
        </SelectField>
        {add.error && <ErrorText>{add.error.message}</ErrorText>}
      </div>
    </Dialog>
  );
}

// --- System -----------------------------------------------------------------------------------

function System() {
  const system = useGet("GET /system", undefined, { every: 15_000 });
  return (
    <Loaded query={system}>
      {(info) => (
        <div className="grid gap-9">
          {!info.sandbox.ready && (
            <p role="alert" className="rounded-panel border border-signal-line bg-signal-soft p-4">
              Teammates cannot run commands on this server, because no isolated environment is
              available. Everything else works. The installation guide explains how to add one.
            </p>
          )}
          <Panel>
            <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-[12rem_minmax(0,1fr)]">
              <Fact name="Version">{info.version}</Fact>
              <Fact name="Address">{info.public_url}</Fact>
              <Fact name="Database">{info.database}</Fact>
              <Fact name="Commands run in">{info.sandbox.description}</Fact>
              <Fact name="Tasks">
                {info.running_tasks} running, at most {info.max_running_tasks} at once
                {info.worker_in_process ? "" : " in each worker"}
              </Fact>
              <Fact name="Several servers">
                {info.redis ? "Supported, Redis is connected" : "No, this is a single server"}
              </Fact>
              <Fact name="Web search">
                {info.web_search ? "Available" : "Not set up. Teammates can still open web pages."}
              </Fact>
              <Fact name="Largest upload">{info.max_upload_mb} MB</Fact>
            </dl>
          </Panel>
          <Section title="For developers">
            <p className="max-w-[65ch]">
              Everything in this app is available through the API.{" "}
              <a
                href="/api/openapi.json"
                className="font-medium text-accent underline underline-offset-2 hover:no-underline"
              >
                Open the API description
              </a>{" "}
              (OpenAPI), or create a token under{" "}
              <TextLink to="/settings/security">Security</TextLink>.
            </p>
          </Section>
        </div>
      )}
    </Loaded>
  );
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{name}</dt>
      <dd className="min-w-0 [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}
