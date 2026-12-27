import { useGet } from "../api/queries";
import type { ModelOut } from "../api/types";
import { size } from "../lib/format";
import { SelectField, TextField } from "./field";
import { TextLink } from "./page";

export function modelLabel(model: ModelOut): string {
  const facts = [
    model.parameters,
    model.size_bytes > 0 && size(model.size_bytes),
    model.tools === false && "cannot use tools",
  ].filter(Boolean);
  return facts.length > 0 ? `${model.name} (${facts.join(", ")})` : model.name;
}

interface ModelPickerProps {
  providerId: string | null;
  model: string;
  onChange: (choice: { provider_id: string | null; model: string }) => void;
  errors?: Record<string, string>;
}

/** Choose a server and one of the models that are installed on it. */
export function ModelPicker({ providerId, model, onChange, errors = {} }: ModelPickerProps) {
  const providers = useGet("GET /providers");
  const fallback = providers.data?.find((p) => p.is_default) ?? providers.data?.[0];
  const provider = providers.data?.find((p) => p.id === providerId) ?? fallback;
  const models = useGet(
    "GET /providers/{provider_id}/models",
    { path: { provider_id: provider?.id ?? "" } },
    { enabled: Boolean(provider) },
  );
  if (providers.data?.length === 0)
    return (
      <p className="rounded-control bg-inset px-3 py-2.5">
        No model is connected yet. <TextLink to="/settings/models">Connect a model</TextLink> so
        teammates can work.
      </p>
    );
  const found = models.data?.models ?? [];
  const chosen = found.find((m) => m.name === (model || provider?.default_model));
  const missing = model && models.data && !found.some((m) => m.name === model);
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <SelectField
        label="Model server"
        value={providerId ?? ""}
        error={errors["provider_id"]}
        onChange={(event) => onChange({ provider_id: event.target.value || null, model: "" })}
      >
        <option value="">{fallback ? `Default (${fallback.name})` : "Default"}</option>
        {providers.data?.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </SelectField>
      {models.data?.error ? (
        <TextField
          label="Model"
          value={model}
          placeholder={provider?.default_model ?? ""}
          error={errors["model"]}
          hint={`The list of models could not be loaded: ${models.data.error}`}
          onChange={(event) => onChange({ provider_id: providerId, model: event.target.value })}
        />
      ) : (
        <SelectField
          label="Model"
          value={model}
          error={
            errors["model"] ?? (missing ? `${model} is not installed on this server.` : undefined)
          }
          hint={
            chosen?.tools === false
              ? "This model cannot call tools itself. It can chat, but works less reliably on tasks."
              : undefined
          }
          onChange={(event) => onChange({ provider_id: providerId, model: event.target.value })}
        >
          <option value="">
            {provider?.default_model ? `Default (${provider.default_model})` : "Default"}
          </option>
          {missing && <option value={model}>{model} (not installed)</option>}
          {found.map((m) => (
            <option key={m.name} value={m.name}>
              {modelLabel(m)}
            </option>
          ))}
        </SelectField>
      )}
    </div>
  );
}
