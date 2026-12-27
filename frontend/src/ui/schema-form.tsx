import { useState } from "react";
import { cx } from "../lib/cx";
import { Check, SelectField, TextArea, TextField } from "./field";

/** The parts of JSON Schema that tools use for their arguments. */
interface Property {
  type?: string | string[];
  title?: string;
  description?: string;
  enum?: unknown[];
  items?: Property;
  anyOf?: Property[];
  maxLength?: number;
}

export type Values = Record<string, unknown>;

function propertiesOf(schema: Record<string, unknown>): Record<string, Property> {
  return (schema["properties"] ?? {}) as Record<string, Property>;
}

function plain(property: Property): Property {
  const options = property.anyOf?.filter((p) => p.type !== "null");
  return options?.length === 1 ? { ...property, ...options[0] } : property;
}

/** "reply_to_message_id" becomes "Reply to message id". */
export function labelOf(name: string): string {
  const words = name
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function asText(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

/** Arguments exactly as they will be used. Nothing is shortened or hidden. */
export function ValueList({ values }: { values: Values }) {
  const entries = Object.entries(values).filter(
    ([, v]) => v !== null && v !== "" && !isEmptyList(v),
  );
  if (entries.length === 0) return <p className="text-muted">No details.</p>;
  return (
    <dl className="grid gap-x-5 gap-y-2.5 sm:grid-cols-[minmax(6rem,auto)_minmax(0,1fr)]">
      {entries.map(([name, value]) => {
        const text =
          Array.isArray(value) && value.every((v) => typeof v === "string")
            ? value.join("\n")
            : asText(value);
        const long = text.length > 90 || text.includes("\n");
        return (
          <div key={name} className="contents">
            <dt className="text-sm text-muted sm:pt-px">{labelOf(name)}</dt>
            <dd
              className={cx(
                "min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]",
                long && "max-h-96 overflow-y-auto rounded-control bg-inset px-3 py-2",
                typeof value === "object" && !Array.isArray(value) && "font-mono text-sm",
              )}
            >
              {text}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

function isEmptyList(value: unknown): boolean {
  return Array.isArray(value) && value.length === 0;
}

interface SchemaFormProps {
  schema: Record<string, unknown>;
  values: Values;
  onChange: (values: Values) => void;
  errors?: Record<string, string>;
}

/** A form for the arguments of a tool. */
export function SchemaForm({ schema, values, onChange, errors = {} }: SchemaFormProps) {
  const required = new Set((schema["required"] ?? []) as string[]);
  return (
    <div className="grid gap-4">
      {Object.entries(propertiesOf(schema)).map(([name, raw]) => {
        const property = plain(raw);
        const shared = {
          label: labelOf(name),
          hint: property.description,
          error: errors[name],
          optional: !required.has(name),
        };
        const set = (value: unknown) => {
          const { [name]: _, ...rest } = values;
          onChange(value === undefined ? rest : { ...rest, [name]: value });
        };
        const value = values[name];
        if (property.enum)
          return (
            <SelectField
              key={name}
              {...shared}
              value={String(value ?? "")}
              onChange={(e) => set(e.target.value || undefined)}
            >
              {!required.has(name) && <option value="">Not set</option>}
              {property.enum.map((option) => (
                <option key={String(option)} value={String(option)}>
                  {String(option)}
                </option>
              ))}
            </SelectField>
          );
        if (property.type === "boolean")
          return (
            <Check
              key={name}
              label={shared.label}
              hint={property.description}
              checked={value === true}
              onChange={(e) => set(e.target.checked)}
            />
          );
        if (property.type === "integer" || property.type === "number")
          return (
            <TextField
              key={name}
              {...shared}
              type="number"
              step={property.type === "integer" ? 1 : "any"}
              value={typeof value === "number" ? value : ""}
              onChange={(e) => set(e.target.value === "" ? undefined : e.target.valueAsNumber)}
            />
          );
        if (property.type === "string") {
          const text = typeof value === "string" ? value : "";
          const long = text.length > 80 || text.includes("\n") || (property.maxLength ?? 0) > 1000;
          return long ? (
            <TextArea key={name} {...shared} value={text} onChange={(e) => set(e.target.value)} />
          ) : (
            <TextField
              key={name}
              {...shared}
              value={text}
              onChange={(e) => set(e.target.value || (required.has(name) ? "" : undefined))}
            />
          );
        }
        if (property.type === "array" && property.items && plain(property.items).type === "string")
          return (
            <TextArea
              key={name}
              {...shared}
              rows={2}
              hint={[property.description, "One per line."].filter(Boolean).join(" ")}
              value={Array.isArray(value) ? value.join("\n") : ""}
              onChange={(e) => set(e.target.value === "" ? undefined : e.target.value.split("\n"))}
              onBlur={() =>
                Array.isArray(value) && set(value.map((v) => String(v).trim()).filter(Boolean))
              }
            />
          );
        return <JsonField key={name} {...shared} value={value} onChange={set} />;
      })}
    </div>
  );
}

function JsonField({
  value,
  onChange,
  error,
  ...rest
}: {
  label: string;
  hint: string | undefined;
  error: string | undefined;
  optional: boolean;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const [text, setText] = useState(value === undefined ? "" : JSON.stringify(value, null, 2));
  const [broken, setBroken] = useState(false);
  return (
    <TextArea
      {...rest}
      mono
      error={broken ? "This is not valid JSON, so the last valid value is used." : error}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        try {
          onChange(event.target.value.trim() ? JSON.parse(event.target.value) : undefined);
          setBroken(false);
        } catch {
          setBroken(true);
        }
      }}
    />
  );
}
