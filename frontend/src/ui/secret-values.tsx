import { PlusIcon, XIcon } from "@phosphor-icons/react";
import { Button, IconButton } from "./button";
import { TextField } from "./field";

export interface SecretRow {
  id: number;
  name: string;
  /** Null keeps the value that is stored on the server, which never sends it back. */
  value: string | null;
}

export const secretRows = (names: string[]): SecretRow[] =>
  names.map((name, id) => ({ id, name, value: null }));

export const secretValues = (rows: SecretRow[]): Record<string, string | null> =>
  Object.fromEntries(rows.filter((r) => r.name.trim()).map((r) => [r.name.trim(), r.value]));

interface SecretValuesProps {
  legend: string;
  hint: string;
  namePlaceholder: string;
  rows: SecretRow[];
  onChange: (rows: SecretRow[]) => void;
}

/** Names with secret values, such as headers or environment variables. */
export function SecretValues({ legend, hint, namePlaceholder, rows, onChange }: SecretValuesProps) {
  const update = (id: number, part: Partial<SecretRow>) =>
    onChange(rows.map((row) => (row.id === id ? { ...row, ...part } : row)));
  return (
    <fieldset className="grid gap-3">
      <legend className="mb-1 font-semibold">{legend}</legend>
      <p className="max-w-prose text-sm text-muted">{hint}</p>
      {rows.map((row) => (
        <div key={row.id} className="flex items-end gap-2">
          <TextField
            label="Name"
            className="min-w-0 flex-1"
            placeholder={namePlaceholder}
            autoComplete="off"
            spellCheck={false}
            value={row.name}
            disabled={row.value === null}
            onChange={(event) => update(row.id, { name: event.target.value })}
          />
          <TextField
            label="Value"
            className="min-w-0 flex-1"
            type="password"
            autoComplete="new-password"
            placeholder={row.value === null ? "Saved, type to replace" : ""}
            value={row.value ?? ""}
            onChange={(event) => update(row.id, { value: event.target.value })}
          />
          <IconButton
            icon={XIcon}
            label={`Remove ${row.name || "this value"}`}
            onClick={() => onChange(rows.filter((r) => r.id !== row.id))}
          />
        </div>
      ))}
      <div>
        <Button
          small
          icon={PlusIcon}
          onClick={() =>
            onChange([
              ...rows,
              { id: Math.max(-1, ...rows.map((r) => r.id)) + 1, name: "", value: "" },
            ])
          }
        >
          Add a value
        </Button>
      </div>
    </fieldset>
  );
}
