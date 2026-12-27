import { CpuIcon, DownloadSimpleIcon, MagnifyingGlassIcon, PlusIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { DetectedOut, ProviderIn, ProviderOut } from "../api/types";
import { size } from "../lib/format";
import { useMe } from "../lib/hooks";
import { Button } from "../ui/button";
import { Confirm, Dialog } from "../ui/dialog";
import { Check, Choice, ErrorText, SelectField, TextField } from "../ui/field";
import { modelLabel } from "../ui/model-picker";
import { Empty, Loaded, Panel, Section } from "../ui/page";
import { Progress } from "../ui/status";

const REFRESH = ["GET /providers", "GET /providers/{provider_id}/models", "GET /overview"] as const;

/** A small, a medium and a large model that can use tools. Any other name works as well. */
const SUGGESTED = [
  { name: "qwen3:1.7b", text: "1.4 GB, for computers with 8 GB of memory" },
  { name: "qwen3:8b", text: "5.2 GB, a good start with 16 GB of memory" },
  { name: "qwen3:30b", text: "19 GB, for a strong graphics card or 32 GB of memory" },
];

export function Models() {
  const me = useMe();
  const providers = useGet("GET /providers");
  const [adding, setAdding] = useState(false);
  return (
    <div className="grid gap-9">
      <p className="max-w-[65ch] text-muted">
        Teammates think with a model you choose. Ollama and any server with an OpenAI-compatible API
        work, on this machine or elsewhere. Nothing leaves your network when the model runs in it.
      </p>
      {me.role === "admin" && <Detect />}
      <Loaded query={providers} rows={2}>
        {(all) =>
          all.length === 0 ? (
            <Empty
              icon={CpuIcon}
              title="No model is connected"
              action={
                <Button look="primary" icon={PlusIcon} onClick={() => setAdding(true)}>
                  Add a model server
                </Button>
              }
            >
              Install Ollama from ollama.com and look for it above, or enter an address yourself.
            </Empty>
          ) : (
            <>
              {all.map((provider) => (
                <Provider key={provider.id} provider={provider} />
              ))}
              <div>
                <Button icon={PlusIcon} onClick={() => setAdding(true)}>
                  Add a model server
                </Button>
              </div>
            </>
          )
        }
      </Loaded>
      {adding && <ProviderForm onClose={() => setAdding(false)} />}
    </div>
  );
}

function Detect() {
  const detect = useAct("POST /providers/detect", { quiet: true });
  const [chosen, setChosen] = useState<DetectedOut | null>(null);
  return (
    <Panel className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p>Look for model servers that already run on this machine.</p>
        <Button
          icon={MagnifyingGlassIcon}
          busy={detect.isPending}
          onClick={() => detect.mutate({})}
        >
          Look for models
        </Button>
      </div>
      {detect.error && <ErrorText>{detect.error.message}</ErrorText>}
      {detect.data && (
        <div role="status">
          {detect.data.length === 0 ? (
            <p className="text-muted">
              Nothing found. If Ollama runs on another machine, add its address yourself.
            </p>
          ) : (
            <ul className="divide-y border-t">
              {detect.data.map((found) => (
                <li
                  key={found.base_url}
                  className="flex items-center justify-between gap-4 pt-3 pb-2"
                >
                  <div className="min-w-0">
                    <p className="font-medium">{found.name}</p>
                    <p className="truncate text-sm text-muted">
                      {found.base_url},{" "}
                      {found.models.length === 0 ? "no models yet" : found.models.join(", ")}
                    </p>
                  </div>
                  {found.already_added ? (
                    <span className="text-sm text-muted">Added</span>
                  ) : (
                    <Button small onClick={() => setChosen(found)}>
                      Add
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {chosen && (
        <ProviderForm
          start={{
            name: chosen.name,
            kind: chosen.kind,
            base_url: chosen.base_url,
            default_model: chosen.models[0] ?? "",
          }}
          onClose={() => {
            setChosen(null);
            detect.reset();
          }}
        />
      )}
    </Panel>
  );
}

function Provider({ provider }: { provider: ProviderOut }) {
  const path = { provider_id: provider.id };
  const models = useGet("GET /providers/{provider_id}/models", { path });
  const [editing, setEditing] = useState(false);
  const [picked, setPicked] = useState("");
  const test = useAct("POST /providers/{provider_id}/test", { quiet: true });
  const remove = useAct("DELETE /providers/{provider_id}", {
    done: `${provider.name} was removed`,
    refresh: [...REFRESH],
  });
  const found = models.data?.models ?? [];
  const model = picked || provider.default_model || found[0]?.name || "";
  return (
    <Section
      title={provider.name}
      aside={
        provider.mine && (
          <div className="flex gap-2">
            <Button small onClick={() => setEditing(true)}>
              Change
            </Button>
            <Confirm
              title={`Remove ${provider.name}?`}
              text="Teammates that use it switch to the default model. Installed models stay on that server."
              action="Remove"
              onConfirm={() => remove.mutateAsync({ path })}
            >
              {(open) => (
                <Button small onClick={open}>
                  Remove
                </Button>
              )}
            </Confirm>
          </div>
        )
      }
    >
      <Panel className="grid gap-5">
        <div>
          <p className="[overflow-wrap:anywhere]">{provider.base_url}</p>
          <p className="text-sm text-muted">
            {[
              provider.kind === "ollama" ? "Ollama" : "OpenAI-compatible",
              provider.is_default && "used unless a teammate has its own choice",
              provider.shared && "shared with everyone here",
              provider.has_key && "with a key",
            ]
              .filter(Boolean)
              .join(", ")}
          </p>
        </div>
        {models.data?.error ? (
          <ErrorText>{models.data.error}</ErrorText>
        ) : (
          <>
            {models.data && found.length === 0 && (
              <p>
                This server has no models yet.{" "}
                {provider.kind === "ollama" && provider.mine && "Download one below."}
              </p>
            )}
            {found.length > 0 && (
              <div className="grid items-end gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                <SelectField
                  label="Installed models"
                  value={model}
                  onChange={(event) => {
                    setPicked(event.target.value);
                    test.reset();
                  }}
                >
                  {!found.some((m) => m.name === model) && (
                    <option value={model}>{model} (not installed)</option>
                  )}
                  {found.map((m) => (
                    <option key={m.name} value={m.name}>
                      {modelLabel(m)}
                    </option>
                  ))}
                </SelectField>
                <Button
                  busy={test.isPending}
                  onClick={() => test.mutate({ path, body: { model } })}
                >
                  Test this model
                </Button>
              </div>
            )}
          </>
        )}
        <div role="status" className="empty:hidden">
          {test.isPending && (
            <p className="text-muted">
              Waiting for an answer. The first time takes longer, because the model has to be
              loaded.
            </p>
          )}
          {test.error && <ErrorText>{test.error.message}</ErrorText>}
          {test.data && (
            <div>
              <p className={test.data.ok ? "font-semibold text-ok" : "font-semibold text-bad"}>
                {test.data.ok ? "The model works" : "The model did not answer well"}
              </p>
              <p className="text-muted">
                Answered in {test.data.seconds.toFixed(1)} seconds
                {test.data.tokens_per_second > 0 &&
                  `, about ${Math.round(test.data.tokens_per_second)} tokens per second`}
                .{" "}
                {test.data.used_tool
                  ? "It can use tools, so it can work on tasks."
                  : "It did not use the test tool. It can chat, but is less reliable on tasks."}
              </p>
            </div>
          )}
        </div>
        {provider.kind === "ollama" && provider.mine && (
          <Pull provider={provider} installed={found.map((m) => m.name)} />
        )}
      </Panel>
      {editing && <ProviderForm provider={provider} onClose={() => setEditing(false)} />}
    </Section>
  );
}

function Pull({ provider, installed }: { provider: ProviderOut; installed: string[] }) {
  const path = { provider_id: provider.id };
  const [name, setName] = useState("");
  const pulls = useGet("GET /providers/{provider_id}/pulls", { path });
  const pull = useAct("POST /providers/{provider_id}/pulls", {
    quiet: true,
    refresh: ["GET /providers/{provider_id}/pulls"],
    onSuccess: () => setName(""),
  });
  const suggestions = SUGGESTED.filter((s) => !installed.includes(s.name));
  return (
    <details className="border-t pt-3" open={installed.length === 0 || undefined}>
      <summary className="min-h-9 font-semibold">Download a model</summary>
      <form
        className="mt-3 grid items-end gap-3 sm:grid-cols-[minmax(0,1fr)_auto]"
        onSubmit={(event) => {
          event.preventDefault();
          pull.mutate({ path, body: { model: name.trim() } });
        }}
      >
        <TextField
          label="Name of the model"
          placeholder="qwen3:8b"
          spellCheck={false}
          autoCapitalize="none"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <Button
          type="submit"
          icon={DownloadSimpleIcon}
          busy={pull.isPending}
          disabled={!name.trim()}
        >
          Download
        </Button>
      </form>
      {pull.error && <ErrorText>{pull.error.message}</ErrorText>}
      {suggestions.length > 0 && (
        <ul className="mt-3 grid gap-1">
          {suggestions.map((s) => (
            <li key={s.name} className="text-sm text-muted">
              <button
                type="button"
                className="min-h-8 font-medium text-accent underline underline-offset-2 hover:no-underline pointer-coarse:min-h-11"
                onClick={() => setName(s.name)}
              >
                {s.name}
              </button>{" "}
              {s.text}
            </li>
          ))}
        </ul>
      )}
      <ul className="mt-3 grid gap-3">
        {pulls.data?.map((job) => (
          <li key={job.model} className="grid gap-1.5">
            <div className="flex justify-between gap-3">
              <span className="font-medium">{job.model}</span>
              <span className="text-sm text-muted">
                {job.done || job.total === 0
                  ? job.status
                  : `${size(job.completed)} of ${size(job.total)}`}
              </span>
            </div>
            {!job.done && (
              <Progress
                value={job.total > 0 ? (100 * job.completed) / job.total : 0}
                label={`Downloading ${job.model}`}
              />
            )}
            <ErrorText>{job.error}</ErrorText>
          </li>
        ))}
      </ul>
    </details>
  );
}

const ADDRESSES: Record<ProviderIn["kind"], string> = {
  ollama: "http://localhost:11434",
  openai_compatible: "http://localhost:8080/v1",
};

function ProviderForm({
  provider,
  start,
  onClose,
}: {
  provider?: ProviderOut;
  start?: Pick<ProviderIn, "name" | "kind" | "base_url" | "default_model">;
  onClose: () => void;
}) {
  const me = useMe();
  const from = provider ?? start;
  const [form, setForm] = useState({
    name: from?.name ?? "Ollama",
    kind: from?.kind ?? ("ollama" as ProviderIn["kind"]),
    base_url: from?.base_url ?? ADDRESSES.ollama,
    default_model: from?.default_model ?? "",
    is_default: provider?.is_default ?? true,
    shared: provider?.shared ?? false,
    max_concurrency: provider?.max_concurrency ?? 1,
  });
  /** Null keeps the stored key. */
  const [key, setKey] = useState<string | null>(provider?.has_key ? null : "");
  const add = useAct("POST /providers", {
    quiet: true,
    done: "Model server added",
    refresh: [...REFRESH],
    onSuccess: onClose,
  });
  const change = useAct("PUT /providers/{provider_id}", {
    quiet: true,
    done: "Saved",
    refresh: [...REFRESH],
    onSuccess: onClose,
  });
  const active = provider ? change : add;
  const errors = active.error instanceof ApiError ? active.error.fields : {};
  const submit = () => {
    const body: ProviderIn = { ...form, api_key: key };
    if (provider) change.mutate({ path: { provider_id: provider.id }, body });
    else add.mutate({ body });
  };
  return (
    <Dialog
      open
      onClose={onClose}
      title={provider ? `Change ${provider.name}` : "Add a model server"}
      onSubmit={submit}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button look="primary" type="submit" busy={active.isPending}>
            {provider ? "Save changes" : "Add server"}
          </Button>
        </>
      }
    >
      <div className="grid gap-5">
        <Choice<ProviderIn["kind"]>
          legend="Kind of server"
          value={form.kind}
          onChange={(kind) =>
            setForm({
              ...form,
              kind,
              base_url: form.base_url === ADDRESSES[form.kind] ? ADDRESSES[kind] : form.base_url,
              name:
                kind === "openai_compatible" && form.name === "Ollama" ? "Model server" : form.name,
            })
          }
          options={[
            { value: "ollama", label: "Ollama" },
            {
              value: "openai_compatible",
              label: "OpenAI-compatible",
              hint: "For example llama.cpp, LM Studio, vLLM, or a hosted service.",
            },
          ]}
        />
        <TextField
          label="Name"
          maxLength={80}
          value={form.name}
          error={errors["name"]}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
        />
        <TextField
          label="Address"
          type="url"
          spellCheck={false}
          value={form.base_url}
          error={errors["base_url"]}
          onChange={(event) => setForm({ ...form, base_url: event.target.value })}
        />
        <TextField
          label="API key"
          optional
          type="password"
          autoComplete="new-password"
          placeholder={key === null ? "Saved, type to replace" : ""}
          hint="Most local servers need none. Stored encrypted."
          value={key ?? ""}
          onChange={(event) => setKey(event.target.value)}
        />
        <TextField
          label="Default model"
          optional
          spellCheck={false}
          value={form.default_model}
          error={errors["default_model"]}
          hint="Used by teammates without their own choice."
          onChange={(event) => setForm({ ...form, default_model: event.target.value })}
        />
        <TextField
          label="Answers at the same time"
          type="number"
          min={1}
          max={64}
          value={Number.isNaN(form.max_concurrency) ? "" : form.max_concurrency}
          error={errors["max_concurrency"]}
          hint="Further requests wait. One is right for most home computers."
          onChange={(event) => setForm({ ...form, max_concurrency: event.target.valueAsNumber })}
        />
        <Check
          label="Use this server by default"
          checked={form.is_default}
          onChange={(event) => setForm({ ...form, is_default: event.target.checked })}
        />
        {me.role === "admin" && (
          <Check
            label="Let everyone on this installation use it"
            checked={form.shared}
            onChange={(event) => setForm({ ...form, shared: event.target.checked })}
          />
        )}
        {active.error && <ErrorText>{active.error.message}</ErrorText>}
      </div>
    </Dialog>
  );
}
