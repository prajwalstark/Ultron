import { ChatCircleDotsIcon, PlusIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { AgentIn, AgentOut, Template } from "../api/types";
import { cx } from "../lib/cx";
import { useAgents } from "../lib/hooks";
import { Button, ButtonLink } from "../ui/button";
import { Check, ErrorText, TextArea, TextField } from "../ui/field";
import { COLORS, Flag, PATTERN_NAMES, PresenceFlag } from "../ui/flag";
import { MemoryEditor } from "../ui/memory-editor";
import { ModelPicker } from "../ui/model-picker";
import { Empty, Loaded, Page, Rows, Section, TabLinks, TextLink } from "../ui/page";
import { TaskRow } from "../ui/task-row";
import { Access, AccessFields } from "./teammate-access";
import { AgentMenu } from "./teammates";

type Form = Required<Omit<AgentIn, "template">> & { template: string };

const BLANK: Form = {
  name: "",
  role: "",
  description: "",
  instructions: "",
  soul: "",
  avatar: { color: "slate", symbol: "halves" },
  template: "custom",
  provider_id: null,
  model: "",
  temperature: 0.3,
  context_tokens: 8192,
  thinking: false,
  permission_level: "assisted",
  toolsets: [],
  can_delegate: false,
  max_steps: 40,
  max_minutes: 60,
  max_parallel: 2,
};

export default function Teammate() {
  const { id } = useParams();
  return id ? <Existing key={id} id={id} /> : <Create />;
}

// --- Adding ---------------------------------------------------------------------------------

function Create() {
  const templates = useGet("GET /templates");
  const [params] = useSearchParams();
  const role = params.get("role");
  if (!role)
    return (
      <Page
        title="Add a teammate"
        back={{ to: "/teammates", label: "Teammates" }}
        intro="Start from a role. Everything can be changed before and after you add the teammate."
      >
        <Loaded query={templates}>{(all) => <Roles templates={all} />}</Loaded>
      </Page>
    );
  return (
    <Loaded query={templates}>
      {(all) => <CreateForm key={role} template={all.find((t) => t.key === role)} />}
    </Loaded>
  );
}

function Roles({ templates }: { templates: Template[] }) {
  const roles = [
    ...templates.map((t) => ({
      key: t.key,
      title: t.role,
      text: t.description,
      avatar: { color: t.color, symbol: t.symbol },
    })),
    {
      key: "custom",
      title: "Your own role",
      text: "Start with an empty page and write the instructions yourself.",
      avatar: BLANK.avatar,
    },
  ];
  return (
    <ul className="grid gap-x-8 sm:grid-cols-2">
      {roles.map((role) => (
        <li key={role.key} className="border-t">
          <ButtonLink
            look="quiet"
            to={`/teammates/new?role=${role.key}`}
            className="h-full w-full items-start! justify-start! gap-4! px-2! py-5 font-normal! whitespace-normal!"
          >
            <Flag avatar={role.avatar} size={48} />
            <span>
              <span className="block text-lg font-semibold">{role.title}</span>
              <span className="block text-muted">{role.text}</span>
            </span>
          </ButtonLink>
        </li>
      ))}
    </ul>
  );
}

function CreateForm({ template }: { template: Template | undefined }) {
  const { agents } = useAgents();
  const navigate = useNavigate();
  const [form, setForm] = useState<Form>(() => {
    if (!template) return BLANK;
    const { key, color, symbol, suggested_apps: _, example: __, toolsets, ...rest } = template;
    return {
      ...BLANK,
      ...rest,
      name: freeName(template.name, agents),
      template: key,
      avatar: { color, symbol },
      toolsets: toolsets as Form["toolsets"],
    };
  });
  const create = useAct("POST /agents", {
    quiet: true,
    done: (agent) => `${agent.name} joined your team`,
    refresh: ["GET /agents", "GET /overview"],
    onSuccess: (agent) => void navigate(`/teammates/${agent.id}/access`, { replace: true }),
  });
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  const change = (part: Partial<Form>) => setForm({ ...form, ...part });
  return (
    <Page
      title={template ? `Add: ${template.role.toLowerCase()}` : "Add your own teammate"}
      heading={
        <span className="flex items-center gap-3">
          <Flag avatar={form.avatar} size={36} />
          {template ? template.role : "Your own teammate"}
        </span>
      }
      back={{ to: "/teammates/new", label: "Roles" }}
      narrow
    >
      <form
        noValidate
        className="grid gap-9"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate({ body: form });
        }}
      >
        <Identity form={form} change={change} errors={fields} />
        <Section title="Personality">
          <TextArea
            label="How should this teammate speak and behave?"
            optional
            rows={2}
            maxLength={8000}
            value={form.soul}
            error={fields["soul"]}
            onChange={(event) => change({ soul: event.target.value })}
          />
        </Section>
        <Section title="Model">
          <ModelPicker
            providerId={form.provider_id}
            model={form.model}
            errors={fields}
            onChange={change}
          />
        </Section>
        <Section title="Permissions">
          <AccessFields form={form} change={change} />
        </Section>
        <Limits form={form} change={change} errors={fields} />
        <div className="grid gap-3">
          {create.error && <ErrorText>{create.error.message}</ErrorText>}
          <div className="flex gap-2">
            <Button
              look="primary"
              type="submit"
              icon={PlusIcon}
              busy={create.isPending}
              disabled={!form.name.trim()}
            >
              Add {form.name.trim() || "teammate"}
            </Button>
            <ButtonLink to="/teammates">Cancel</ButtonLink>
          </div>
          <p className="text-sm text-muted">Next, you choose which apps this teammate may use.</p>
        </div>
      </form>
    </Page>
  );
}

/** "Ada", then "Ada 2" when there is an Ada already. */
function freeName(name: string, agents: AgentOut[]): string {
  const taken = new Set(agents.map((a) => a.name.toLowerCase()));
  if (!taken.has(name.toLowerCase())) return name;
  let n = 2;
  while (taken.has(`${name} ${n}`.toLowerCase())) n += 1;
  return `${name} ${n}`;
}

// --- Fields shared by adding and editing ------------------------------------------------------

type ProfileForm = Omit<Form, "soul" | "template" | "permission_level" | "toolsets">;
interface PartProps {
  form: ProfileForm;
  change: (part: Partial<ProfileForm>) => void;
  errors: Record<string, string>;
}

function Identity({ form, change, errors }: PartProps) {
  return (
    <div className="grid gap-5">
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          label="Name"
          required
          maxLength={60}
          value={form.name}
          error={errors["name"]}
          onChange={(event) => change({ name: event.target.value })}
        />
        <TextField
          label="Role"
          optional
          maxLength={120}
          value={form.role}
          error={errors["role"]}
          onChange={(event) => change({ role: event.target.value })}
        />
      </div>
      <FlagPicker avatar={form.avatar} onChange={(avatar) => change({ avatar })} />
      <TextArea
        label="Description"
        optional
        rows={2}
        maxLength={2000}
        hint="Other teammates read this to decide whom to hand work to."
        value={form.description}
        error={errors["description"]}
        onChange={(event) => change({ description: event.target.value })}
      />
      <TextArea
        label="Instructions"
        optional
        rows={8}
        maxLength={20_000}
        hint="What to do, in which order, and what to watch out for. Sent with every message."
        value={form.instructions}
        error={errors["instructions"]}
        onChange={(event) => change({ instructions: event.target.value })}
      />
    </div>
  );
}

function FlagPicker({
  avatar,
  onChange,
}: {
  avatar: Form["avatar"];
  onChange: (avatar: Form["avatar"]) => void;
}) {
  const option =
    "relative grid h-11 cursor-pointer place-items-center rounded-control has-checked:bg-accent-soft has-checked:outline-2 has-checked:-outline-offset-2 has-checked:outline-accent has-focus-visible:outline-3 has-focus-visible:outline-ink";
  return (
    <div className="grid gap-3 sm:grid-cols-2 sm:gap-5">
      <fieldset>
        <legend className="mb-1 font-semibold">Flag pattern</legend>
        <div className="grid max-w-88 grid-cols-8">
          {PATTERN_NAMES.map((symbol) => (
            <label key={symbol} className={option} title={symbol}>
              <input
                type="radio"
                name="pattern"
                className="sr-only"
                aria-label={symbol}
                checked={avatar.symbol === symbol}
                onChange={() => onChange({ ...avatar, symbol })}
              />
              <Flag avatar={{ ...avatar, symbol }} size={28} />
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="mb-1 font-semibold">Flag color</legend>
        <div className="grid max-w-88 grid-cols-8">
          {COLORS.map((color) => (
            <label key={color} className={option} title={color}>
              <input
                type="radio"
                name="color"
                className="sr-only"
                aria-label={color}
                checked={avatar.color === color}
                onChange={() => onChange({ ...avatar, color })}
              />
              <Flag avatar={{ ...avatar, color }} size={28} />
            </label>
          ))}
        </div>
      </fieldset>
    </div>
  );
}

function Limits({ form, change, errors }: PartProps) {
  const number = (
    name: "max_steps" | "max_minutes" | "max_parallel" | "temperature" | "context_tokens",
  ) => ({
    type: "number",
    value: Number.isNaN(form[name]) ? "" : form[name],
    error: errors[name],
    onChange: (event: { target: HTMLInputElement }) =>
      change({ [name]: event.target.valueAsNumber }),
  });
  return (
    <details className="group">
      <summary className="min-h-9 text-lg font-semibold">Limits and model settings</summary>
      <div className="mt-3 grid gap-5 sm:grid-cols-3">
        <TextField label="Steps per task" min={1} max={500} {...number("max_steps")} />
        <TextField label="Minutes per task" min={1} max={1440} {...number("max_minutes")} />
        <TextField label="Tasks at once" min={1} max={10} {...number("max_parallel")} />
        <TextField
          label="Temperature"
          min={0}
          max={2}
          step={0.1}
          hint="Low is predictable, high is varied."
          {...number("temperature")}
        />
        <TextField
          label="Context size"
          min={4096}
          step={1024}
          hint="In tokens. More memory of the task, but more RAM."
          {...number("context_tokens")}
        />
      </div>
      <div className="mt-5 grid gap-4">
        <Check
          label="Think before answering"
          hint="Slower, and often better on hard tasks. Only for models that support it."
          checked={form.thinking}
          onChange={(event) => change({ thinking: event.target.checked })}
        />
        <Check
          label="May hand work to other teammates"
          hint="Helpers never get more permission than this teammate, and cannot hand work on without end."
          checked={form.can_delegate}
          onChange={(event) => change({ can_delegate: event.target.checked })}
        />
      </div>
    </details>
  );
}

// --- Editing ----------------------------------------------------------------------------------

const TABS = [
  { key: "", label: "Profile" },
  { key: "access", label: "Permissions" },
  { key: "memory", label: "Memory" },
  { key: "history", label: "History" },
];

function Existing({ id }: { id: string }) {
  const { tab = "" } = useParams();
  const agent = useGet("GET /agents/{agent_id}", { path: { agent_id: id } });
  const back = { to: "/teammates", label: "Teammates" };
  if (!agent.data)
    return (
      <Page title="Teammate" back={back}>
        <Loaded query={agent}>{() => null}</Loaded>
      </Page>
    );
  const { data } = agent;
  return (
    <Page
      title={data.name}
      back={back}
      narrow
      heading={
        <span className="flex items-center gap-3.5">
          <PresenceFlag agent={data} size={40} />
          {data.name}
        </span>
      }
      intro={data.archived_at ? "This teammate is archived and does not take on work." : data.role}
      actions={
        <>
          {!data.archived_at && (
            <ButtonLink to={`/chat?with=${id}`} icon={ChatCircleDotsIcon}>
              Chat
            </ButtonLink>
          )}
          <AgentMenu agent={data} />
        </>
      }
    >
      <TabLinks
        label={data.name}
        items={TABS.map((t) => ({
          to: `/teammates/${id}${t.key && `/${t.key}`}`,
          label: t.label,
          current: t.key === tab,
        }))}
      />
      {tab === "access" ? (
        <Access agent={data} />
      ) : tab === "memory" ? (
        <Memory agent={data} />
      ) : tab === "history" ? (
        <History agent={data} />
      ) : (
        <Profile agent={data} />
      )}
    </Page>
  );
}

function Profile({ agent }: { agent: AgentOut }) {
  const [edits, setEdits] = useState<Partial<ProfileForm>>({});
  const form: ProfileForm = { ...agent, ...edits };
  const save = useAct("PATCH /agents/{agent_id}", {
    quiet: true,
    done: "Saved",
    refresh: ["GET /agents", "GET /agents/{agent_id}"],
    onSuccess: () => setEdits({}),
  });
  const fields = save.error instanceof ApiError ? save.error.fields : {};
  const change = (part: Partial<ProfileForm>) => setEdits({ ...edits, ...part });
  const dirty = Object.keys(edits).length > 0;
  return (
    <form
      noValidate
      className="grid gap-9"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate({ path: { agent_id: agent.id }, body: edits });
      }}
    >
      <Identity form={form} change={change} errors={fields} />
      <Section title="Model">
        <ModelPicker
          providerId={form.provider_id}
          model={form.model}
          errors={fields}
          onChange={change}
        />
      </Section>
      <Limits form={form} change={change} errors={fields} />
      <SaveBar
        dirty={dirty}
        busy={save.isPending}
        error={save.error?.message}
        onDiscard={() => {
          setEdits({});
          save.reset();
        }}
      />
    </form>
  );
}

/** Appears at the bottom of the window as soon as there is something to save. */
export function SaveBar({
  dirty,
  busy,
  error,
  onDiscard,
}: {
  dirty: boolean;
  busy: boolean;
  error?: string | undefined;
  onDiscard: () => void;
}) {
  if (!dirty && !busy) return null;
  return (
    <div
      className={cx(
        "sticky bottom-[calc(4.25rem+env(safe-area-inset-bottom))] z-10 grid gap-2 rounded-panel border bg-surface p-3 shadow-float lg:bottom-4",
      )}
    >
      {error && <ErrorText>{error}</ErrorText>}
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto pl-1 text-muted">You have unsaved changes.</p>
        <Button onClick={onDiscard}>Discard</Button>
        <Button look="primary" type="submit" busy={busy}>
          Save changes
        </Button>
      </div>
    </div>
  );
}

function Memory({ agent }: { agent: AgentOut }) {
  const memory = useGet("GET /memory");
  return (
    <Loaded query={memory}>
      {(files) => (
        <div className="grid gap-5">
          {["SOUL.md", "MEMORY.md"].map((name) => {
            const file = files.find((f) => f.file === name && f.owner_id === agent.id);
            return file && <MemoryEditor key={name} file={file} />;
          })}
          <p className="text-muted">
            What every teammate knows about you is under{" "}
            <TextLink to="/settings/memory">Settings, Memory</TextLink>.
          </p>
        </div>
      )}
    </Loaded>
  );
}

function History({ agent }: { agent: AgentOut }) {
  const tasks = useGet("GET /tasks", { query: { agent_id: agent.id } });
  return (
    <Loaded query={tasks}>
      {(page) =>
        page.tasks.length === 0 ? (
          <Empty icon={ChatCircleDotsIcon} title={`${agent.name} has not worked on a task yet`}>
            Chats do not count as tasks. They stay under Chat.
          </Empty>
        ) : (
          <div className="grid gap-4">
            <Rows>
              {page.tasks.map((task) => (
                <TaskRow key={task.id} task={task} agent={agent} />
              ))}
            </Rows>
            <p>
              <TextLink to={`/tasks?teammate=${agent.id}`}>
                Search all tasks of {agent.name}
              </TextLink>
            </p>
          </div>
        )
      }
    </Loaded>
  );
}
