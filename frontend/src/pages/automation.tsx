import { ArrowsClockwiseIcon, PlayIcon, TrashIcon } from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { ApiError, call } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { AutomationOut, ScheduleConfig } from "../api/types";
import { dateTime, describeTrigger, WEEKDAYS } from "../lib/format";
import { useAgents, useMe, useSettled } from "../lib/hooks";
import { Button, ButtonLink } from "../ui/button";
import { Confirm } from "../ui/dialog";
import { Check, ErrorText, SelectField, TextArea, TextField } from "../ui/field";
import { CopyButton } from "../ui/markdown";
import { Failed, Loaded, Loading, Page, Panel, Rows, Section, TextLink, Time } from "../ui/page";
import { KINDS } from "./automations";
import { SaveBar } from "./teammate";

type Kind = AutomationOut["kind"];
type Config = Record<string, unknown>;

export default function Automation() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const kind = params.get("when");
  if (id) return <Existing key={id} id={id} />;
  if (!kind || !(kind in KINDS)) return <Kinds />;
  return <Create key={kind} kind={kind as Kind} />;
}

function Kinds() {
  return (
    <Page
      title="Add an automation"
      back={{ to: "/automations", label: "Automations" }}
      intro="What should start the task?"
      narrow
    >
      <ul className="border-b">
        {(Object.keys(KINDS) as Kind[]).map((key) => {
          const kind = KINDS[key];
          return (
            <li key={key} className="border-t">
              <ButtonLink
                look="quiet"
                to={`/automations/new?when=${key}`}
                className="w-full justify-start! gap-4! px-2! py-4 font-normal! whitespace-normal!"
              >
                <kind.icon size={28} className="shrink-0 text-accent" aria-hidden="true" />
                <span>
                  <span className="block font-semibold">{kind.label}</span>
                  <span className="block text-muted">{kind.text}</span>
                </span>
              </ButtonLink>
            </li>
          );
        })}
      </ul>
    </Page>
  );
}

interface Form {
  name: string;
  prompt: string;
  agent_id: string;
  project_id: string | null;
  config: Config;
}

function startConfig(kind: Kind, timezone: string): Config {
  switch (kind) {
    case "schedule":
      return {
        mode: "weekly",
        time: "09:00",
        weekdays: [1, 2, 3, 4, 5],
        day: 1,
        cron: "0 9 * * 1-5",
        at: "",
        timezone,
      };
    case "email":
      return { connection_id: "", from: "", subject: "", important_only: false };
    case "github":
      return { event: "issue_opened", repo: "", branch: "", reviewer: "", connection_id: "" };
    case "internal":
      return { event: "task.failed", agent_id: "" };
    default:
      return {};
  }
}

function Create({ kind }: { kind: Kind }) {
  const me = useMe();
  const { agents } = useAgents();
  const navigate = useNavigate();
  const [form, setForm] = useState<Form>({
    name: "",
    prompt: "",
    agent_id: "",
    project_id: null,
    config: startConfig(kind, me.timezone),
  });
  const agentId = form.agent_id || agents[0]?.id || "";
  const create = useAct("POST /automations", {
    quiet: true,
    done: "Automation added",
    refresh: ["GET /automations", "GET /overview"],
    onSuccess: (made) =>
      void navigate(`/automations/${made.id}`, {
        replace: true,
        state: made.hook_secret ? { secret: made.hook_secret } : null,
      }),
  });
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  return (
    <Page
      title="Add an automation"
      heading={KINDS[kind].label}
      back={{ to: "/automations/new", label: "Other triggers" }}
      narrow
    >
      <form
        noValidate
        className="grid gap-9"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate({ body: { ...form, agent_id: agentId, kind } });
        }}
      >
        <Trigger
          kind={kind}
          config={form.config}
          onChange={(config) => setForm({ ...form, config })}
          errors={fields}
        />
        <Work
          form={{ ...form, agent_id: agentId }}
          kind={kind}
          change={(part) => setForm({ ...form, ...part })}
          errors={fields}
        />
        <div className="grid gap-3">
          {create.error && <ErrorText>{create.error.message}</ErrorText>}
          <div className="flex gap-2">
            <Button
              look="primary"
              type="submit"
              busy={create.isPending}
              disabled={!form.name.trim() || !form.prompt.trim() || !agentId}
            >
              Add automation
            </Button>
            <ButtonLink to="/automations">Cancel</ButtonLink>
          </div>
        </div>
      </form>
    </Page>
  );
}

function Existing({ id }: { id: string }) {
  const automations = useGet("GET /automations");
  const found = automations.data?.find((a) => a.id === id);
  if (found) return <Edit automation={found} />;
  return (
    <Page title="Automation" back={{ to: "/automations", label: "Automations" }} narrow>
      {automations.data ? (
        <p className="text-muted">This automation no longer exists.</p>
      ) : automations.error ? (
        <Failed error={automations.error} retry={automations.refetch} />
      ) : (
        <Loading />
      )}
    </Page>
  );
}

function Edit({ automation }: { automation: AutomationOut }) {
  const path = { automation_id: automation.id };
  const navigate = useNavigate();
  const location = useLocation();
  const [secret, setSecret] = useState(
    (location.state as { secret?: string } | null)?.secret ?? "",
  );
  const [edits, setEdits] = useState<Partial<Form>>({});
  const refresh = [
    "GET /automations",
    "GET /overview",
    "GET /automations/{automation_id}/runs",
  ] as const;
  const save = useAct("PATCH /automations/{automation_id}", {
    quiet: true,
    done: "Saved",
    refresh: [...refresh],
    onSuccess: () => setEdits({}),
  });
  const run = useAct("POST /automations/{automation_id}/run", { refresh: [...refresh] });
  const toggle = useAct("PATCH /automations/{automation_id}", { refresh: [...refresh] });
  const remove = useAct("DELETE /automations/{automation_id}", {
    done: "Automation deleted",
    refresh: ["GET /automations", "GET /overview"],
    onSuccess: () => void navigate("/automations", { replace: true }),
  });
  const fields = save.error instanceof ApiError ? save.error.fields : {};
  const form: Form = {
    name: automation.name,
    prompt: automation.prompt,
    agent_id: automation.agent_id ?? "",
    project_id: automation.project_id,
    config: automation.config,
    ...edits,
  };
  return (
    <Page
      title={automation.name}
      back={{ to: "/automations", label: "Automations" }}
      narrow
      intro={
        <>
          {describeTrigger(automation)}.{" "}
          {!automation.enabled
            ? "It is switched off."
            : automation.next_run_at && `Next run: ${dateTime(automation.next_run_at)}.`}
        </>
      }
      actions={
        <>
          <Button
            icon={PlayIcon}
            busy={run.isPending}
            onClick={() =>
              run.mutate(
                { path },
                { onSuccess: (made) => made.task_id && void navigate(`/tasks/${made.task_id}`) },
              )
            }
          >
            Run now
          </Button>
          <Button
            busy={toggle.isPending}
            onClick={() => toggle.mutate({ path, body: { enabled: !automation.enabled } })}
          >
            {automation.enabled ? "Switch off" : "Switch on"}
          </Button>
          <Confirm
            title="Delete this automation?"
            text="It stops for good. Tasks it already created stay."
            action="Delete automation"
            onConfirm={() => remove.mutateAsync({ path })}
          >
            {(open) => (
              <Button icon={TrashIcon} onClick={open}>
                Delete
              </Button>
            )}
          </Confirm>
        </>
      }
    >
      <div className="grid gap-9">
        {automation.last_error && (
          <p role="alert" className="rounded-panel border border-bad bg-bad-soft p-4">
            {automation.last_error}
          </p>
        )}
        {automation.hook_url && (
          <Hook automation={automation} secret={secret} onSecret={setSecret} />
        )}
        <form
          noValidate
          className="grid gap-9"
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate({ path, body: edits });
          }}
        >
          <Trigger
            kind={automation.kind}
            config={form.config}
            onChange={(config) => setEdits({ ...edits, config })}
            errors={fields}
          />
          <Work
            form={form}
            kind={automation.kind}
            change={(part) => setEdits({ ...edits, ...part })}
            errors={fields}
          />
          <SaveBar
            dirty={Object.keys(edits).length > 0}
            busy={save.isPending}
            error={save.error?.message}
            onDiscard={() => {
              setEdits({});
              save.reset();
            }}
          />
        </form>
        <Runs id={automation.id} />
      </div>
    </Page>
  );
}

function Hook({
  automation,
  secret,
  onSecret,
}: {
  automation: AutomationOut;
  secret: string;
  onSecret: (secret: string) => void;
}) {
  const replace = useAct("POST /automations/{automation_id}/secret", {
    onSuccess: (made) => onSecret(made.hook_secret),
  });
  const github = automation.kind === "github";
  return (
    <Section title={github ? "GitHub webhook" : "Web address"}>
      <Panel className="grid gap-4">
        {github && (
          <p>
            {automation.config["connection_id"]
              ? "New events are looked up every minute. For an instant start, add this webhook on GitHub as well."
              : "Add this webhook on GitHub, in the repository's settings under Webhooks, with content type application/json."}
          </p>
        )}
        <Copyable label="Address" value={automation.hook_url} />
        {secret ? (
          <div className="rounded-control border border-signal-line bg-signal-soft p-3">
            <Copyable label="Secret" value={secret} />
            <p className="mt-2 text-sm">Copy it now. For safety it is not shown again.</p>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            <p className="flex-1 basis-60 text-muted">
              The secret was shown when it was created. If it is lost, make a new one; the old one
              then stops working.
            </p>
            <Button
              small
              icon={ArrowsClockwiseIcon}
              busy={replace.isPending}
              onClick={() => replace.mutate({ path: { automation_id: automation.id } })}
            >
              New secret
            </Button>
          </div>
        )}
        {!github && (
          <details>
            <summary className="min-h-8 font-medium">How to call it</summary>
            <p className="mt-1 max-w-[65ch] text-muted">
              Send a POST request with the secret in the header{" "}
              <code className="font-mono">X-OpenTeammate-Token</code>, or sign the body with
              HMAC-SHA256 and send the result as{" "}
              <code className="font-mono">X-OpenTeammate-Signature: sha256=…</code>. The body is
              handed to the teammate as untrusted text.
            </p>
          </details>
        )}
      </Panel>
    </Section>
  );
}

function Copyable({ label, value }: { label: string; value: string }) {
  return (
    // biome-ignore lint/a11y/useSemanticElements: a fieldset is for form fields
    <div role="group" aria-label={label}>
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">{label}</span>
        <CopyButton text={value} />
      </div>
      <code className="block font-mono text-sm [overflow-wrap:anywhere]">{value}</code>
    </div>
  );
}

function Runs({ id }: { id: string }) {
  const runs = useGet("GET /automations/{automation_id}/runs", { path: { automation_id: id } });
  return (
    <Section title="Past runs">
      <Loaded query={runs} rows={2}>
        {(all) =>
          all.length === 0 ? (
            <p className="border-t pt-3 text-muted">
              It has not run yet. Use Run now to try it with your real settings.
            </p>
          ) : (
            <Rows>
              {all.map((run) => (
                <li key={run.id} className="flex items-baseline justify-between gap-4 px-4 py-2.5">
                  <span className="min-w-0">
                    {run.task_id ? (
                      <TextLink to={`/tasks/${run.task_id}`}>
                        {run.summary || "Open the task"}
                      </TextLink>
                    ) : (
                      run.summary || "The task was deleted"
                    )}
                  </span>
                  <Time at={run.created_at} className="shrink-0 text-sm text-muted" />
                </li>
              ))}
            </Rows>
          )
        }
      </Loaded>
    </Section>
  );
}

// --- What to do -------------------------------------------------------------------------------

function Work({
  form,
  kind,
  change,
  errors,
}: {
  form: Form;
  kind: Kind;
  change: (part: Partial<Form>) => void;
  errors: Record<string, string>;
}) {
  const { agents } = useAgents();
  const projects = useGet("GET /projects");
  return (
    <Section title="What should happen">
      <div className="grid gap-5">
        <TextArea
          label="Task"
          rows={4}
          maxLength={20_000}
          value={form.prompt}
          error={errors["prompt"]}
          hint={
            kind === "schedule"
              ? "Write it as if you gave the task yourself."
              : "Write it as if you gave the task yourself. The email, event or message that started it is added below your text."
          }
          onChange={(event) => change({ prompt: event.target.value })}
        />
        <div className="grid gap-5 sm:grid-cols-2">
          <SelectField
            label="Teammate"
            value={form.agent_id}
            error={errors["agent_id"]}
            onChange={(event) => change({ agent_id: event.target.value })}
          >
            {!agents.some((a) => a.id === form.agent_id) && (
              <option value="">Choose a teammate</option>
            )}
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name}
              </option>
            ))}
          </SelectField>
          <SelectField
            label="Project"
            optional
            value={form.project_id ?? ""}
            onChange={(event) => change({ project_id: event.target.value || null })}
          >
            <option value="">None</option>
            {projects.data?.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </SelectField>
        </div>
        <TextField
          label="Name of this automation"
          maxLength={120}
          value={form.name}
          error={errors["name"]}
          onChange={(event) => change({ name: event.target.value })}
        />
      </div>
    </Section>
  );
}

// --- When -------------------------------------------------------------------------------------

interface TriggerProps {
  config: Config;
  onChange: (config: Config) => void;
  errors: Record<string, string>;
}

function Trigger({ kind, ...props }: TriggerProps & { kind: Kind }) {
  if (kind === "webhook") return null;
  return (
    <Section title="When">
      {kind === "schedule" && <Schedule {...props} />}
      {kind === "email" && <Email {...props} />}
      {kind === "github" && <GitHub {...props} />}
      {kind === "internal" && <Internal {...props} />}
    </Section>
  );
}

const text = (value: unknown) => (typeof value === "string" ? value : "");

function Schedule({ config, onChange, errors }: TriggerProps) {
  const schedule = config as unknown as Required<ScheduleConfig>;
  const set = (part: Partial<ScheduleConfig>) => onChange({ ...config, ...part });
  const zones = Intl.supportedValuesOf("timeZone");
  if (!zones.includes(schedule.timezone)) zones.unshift(schedule.timezone);
  const settled = useSettled(JSON.stringify(schedule), 300);
  const preview = useQuery({
    queryKey: ["preview", settled],
    queryFn: ({ signal }) =>
      call("POST /automations/preview", { body: JSON.parse(settled) as ScheduleConfig, signal }),
    retry: false,
  });
  return (
    <div className="grid gap-5">
      <div className="grid gap-5 sm:grid-cols-3">
        <SelectField
          label="How often"
          value={schedule.mode}
          onChange={(event) => set({ mode: event.target.value as ScheduleConfig["mode"] })}
        >
          <option value="hourly">Every hour</option>
          <option value="daily">Every day</option>
          <option value="weekly">On certain weekdays</option>
          <option value="monthly">Every month</option>
          <option value="once">Once</option>
          <option value="cron">Cron expression</option>
        </SelectField>
        {schedule.mode === "monthly" && (
          <TextField
            label="Day of the month"
            type="number"
            min={1}
            max={31}
            value={Number.isNaN(schedule.day) ? "" : schedule.day}
            error={errors["day"]}
            hint={
              schedule.day === 31
                ? "The last day of every month."
                : schedule.day > 28
                  ? "Months without this day are skipped."
                  : undefined
            }
            onChange={(event) => set({ day: event.target.valueAsNumber })}
          />
        )}
        {schedule.mode === "hourly" ? (
          <TextField
            label="Minutes past the hour"
            type="number"
            min={0}
            max={59}
            value={Number(schedule.time.slice(3))}
            onChange={(event) => {
              const minute = Math.min(59, Math.max(0, event.target.valueAsNumber || 0));
              set({ time: `00:${String(minute).padStart(2, "0")}` });
            }}
          />
        ) : schedule.mode === "once" ? (
          <TextField
            label="Date and time"
            type="datetime-local"
            value={schedule.at}
            error={errors["at"]}
            onChange={(event) => set({ at: event.target.value })}
          />
        ) : schedule.mode === "cron" ? (
          <TextField
            label="Expression"
            value={schedule.cron}
            error={errors["cron"]}
            hint="Minute, hour, day, month, weekday."
            onChange={(event) => set({ cron: event.target.value })}
          />
        ) : (
          <TextField
            label="Time"
            type="time"
            value={schedule.time}
            error={errors["time"]}
            onChange={(event) => set({ time: event.target.value })}
          />
        )}
        <SelectField
          label="Time zone"
          value={schedule.timezone}
          onChange={(event) => set({ timezone: event.target.value })}
        >
          {zones.map((zone) => (
            <option key={zone} value={zone}>
              {zone.replace(/_/g, " ")}
            </option>
          ))}
        </SelectField>
      </div>
      {schedule.mode === "weekly" && (
        <fieldset>
          <legend className="mb-1.5 font-semibold">Days</legend>
          <div className="flex flex-wrap gap-2">
            {[1, 2, 3, 4, 5, 6, 0].map((day) => (
              <label
                key={day}
                className="flex min-h-11 cursor-pointer items-center gap-2 rounded-control border border-control bg-surface px-3 hover:bg-hover has-checked:border-accent has-checked:bg-accent-soft md:min-h-10"
              >
                <input
                  type="checkbox"
                  className="size-4 accent-(--accent)"
                  checked={schedule.weekdays.includes(day)}
                  onChange={(event) =>
                    set({
                      weekdays: event.target.checked
                        ? [...schedule.weekdays, day]
                        : schedule.weekdays.filter((d) => d !== day),
                    })
                  }
                />
                {WEEKDAYS[day]}
              </label>
            ))}
          </div>
          {errors["weekdays"] && <ErrorText>{errors["weekdays"]}</ErrorText>}
        </fieldset>
      )}
      <div role="status" className="text-sm">
        {preview.data ? (
          preview.data.runs.length > 0 ? (
            <>
              <p className="font-semibold">The next runs, in your own time</p>
              <ul className="text-muted">
                {preview.data.runs.slice(0, 3).map((run) => (
                  <li key={run}>{dateTime(run)}</li>
                ))}
              </ul>
            </>
          ) : (
            <p className="text-bad">This time has passed. Choose a time in the future.</p>
          )
        ) : preview.error ? (
          <p className="text-muted">{preview.error.message}</p>
        ) : null}
      </div>
    </div>
  );
}

/** Accounts that can be watched for this kind of event. */
function useAccounts(trigger: "email" | "github") {
  const { data } = useGet("GET /integrations");
  return {
    loading: !data,
    accounts: (data ?? [])
      .filter((app) => app.trigger === trigger)
      .flatMap((app) =>
        app.connections.map((c) => ({ id: c.id, label: `${app.name}: ${c.account}` })),
      ),
  };
}

function Email({ config, onChange, errors }: TriggerProps) {
  const { accounts, loading } = useAccounts("email");
  if (!loading && accounts.length === 0)
    return (
      <p className="rounded-control bg-inset px-3 py-2.5">
        No email account is connected. <TextLink to="/integrations">Connect one first</TextLink>.
      </p>
    );
  return (
    <div className="grid gap-5">
      <SelectField
        label="Mailbox"
        value={text(config["connection_id"])}
        error={errors["connection_id"]}
        onChange={(event) => onChange({ ...config, connection_id: event.target.value })}
      >
        <option value="">Choose a mailbox</option>
        {accounts.map((account) => (
          <option key={account.id} value={account.id}>
            {account.label}
          </option>
        ))}
      </SelectField>
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField
          label="Only from"
          optional
          placeholder="name@example.com or example.com"
          value={text(config["from"])}
          error={errors["from"]}
          onChange={(event) => onChange({ ...config, from: event.target.value })}
        />
        <TextField
          label="Only with this in the subject"
          optional
          value={text(config["subject"])}
          error={errors["subject"]}
          onChange={(event) => onChange({ ...config, subject: event.target.value })}
        />
      </div>
      <Check
        label="Only email marked as important"
        checked={config["important_only"] === true}
        onChange={(event) => onChange({ ...config, important_only: event.target.checked })}
      />
    </div>
  );
}

function GitHub({ config, onChange, errors }: TriggerProps) {
  const { accounts } = useAccounts("github");
  const event = text(config["event"]);
  return (
    <div className="grid gap-5 sm:grid-cols-2">
      <SelectField
        label="Event"
        value={event}
        onChange={(e) => onChange({ ...config, event: e.target.value })}
      >
        <option value="issue_opened">An issue is opened</option>
        <option value="pull_request_opened">A pull request is opened</option>
        <option value="review_requested">A review is requested</option>
        <option value="ci_failed">A CI run fails</option>
        <option value="push">Someone pushes</option>
      </SelectField>
      <TextField
        label="Repository"
        placeholder="owner/name"
        value={text(config["repo"])}
        error={errors["repo"]}
        onChange={(e) => onChange({ ...config, repo: e.target.value })}
      />
      {(event === "push" || event === "ci_failed") && (
        <TextField
          label="Only on this branch"
          optional
          value={text(config["branch"])}
          error={errors["branch"]}
          onChange={(e) => onChange({ ...config, branch: e.target.value })}
        />
      )}
      {event === "review_requested" && (
        <TextField
          label="Only for this reviewer"
          optional
          placeholder="GitHub user name"
          value={text(config["reviewer"])}
          error={errors["reviewer"]}
          onChange={(e) => onChange({ ...config, reviewer: e.target.value })}
        />
      )}
      <SelectField
        label="Notice events through"
        value={text(config["connection_id"])}
        error={errors["connection_id"]}
        hint={
          accounts.length === 0 ? (
            <>
              Without a <TextLink to="/integrations/github">connected GitHub account</TextLink>, you
              get an address to add as a webhook.
            </>
          ) : undefined
        }
        onChange={(e) => onChange({ ...config, connection_id: e.target.value })}
      >
        <option value="">A webhook only</option>
        {accounts.map((account) => (
          <option key={account.id} value={account.id}>
            {account.label}
          </option>
        ))}
      </SelectField>
    </div>
  );
}

function Internal({ config, onChange, errors }: TriggerProps) {
  const { agents } = useAgents();
  return (
    <div className="grid gap-5 sm:grid-cols-2">
      <SelectField
        label="Event"
        value={text(config["event"])}
        error={errors["event"]}
        onChange={(event) => onChange({ ...config, event: event.target.value })}
      >
        <option value="task.created">A task is created</option>
        <option value="task.completed">A task is completed</option>
        <option value="task.failed">A task fails</option>
        <option value="approval.requested">A teammate asks for approval</option>
      </SelectField>
      <SelectField
        label="Only for this teammate"
        optional
        value={text(config["agent_id"])}
        hint="Tasks that an automation created never start another one."
        onChange={(event) => onChange({ ...config, agent_id: event.target.value })}
      >
        <option value="">Anyone</option>
        {agents.map((agent) => (
          <option key={agent.id} value={agent.id}>
            {agent.name}
          </option>
        ))}
      </SelectField>
    </div>
  );
}
