import { PlusIcon, XIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ApiError } from "../api/client";
import { useAct, useGet } from "../api/queries";
import type { Parameter, RestToolIn, RestToolOut } from "../api/types";
import { Button, IconButton } from "../ui/button";
import { Confirm } from "../ui/dialog";
import { Check, Choice, ErrorText, SelectField, TextArea, TextField } from "../ui/field";
import { Loaded, Page, Panel, Section } from "../ui/page";
import { labelOf, SchemaForm, type Values } from "../ui/schema-form";
import { SecretValues, secretRows, secretValues } from "../ui/secret-values";
import { RISK_ORDER, riskLabel, riskText } from "../ui/status";

const BACK = { to: "/integrations", label: "Integrations" };

export default function CustomTool() {
  const { id = "new" } = useParams();
  const tools = useGet("GET /rest-tools", undefined, { enabled: id !== "new" });
  if (id === "new") return <Editor key="new" />;
  const tool = tools.data?.find((t) => t.id === id);
  if (tool) return <Editor key={tool.id} tool={tool} />;
  return (
    <Page title="Your own tool" back={BACK} narrow>
      <Loaded query={tools}>
        {() => <p className="text-muted">This tool no longer exists.</p>}
      </Loaded>
    </Page>
  );
}

type Method = NonNullable<RestToolIn["method"]>;
type Risk = NonNullable<RestToolIn["risk"]>;
const METHODS: Method[] = ["GET", "POST", "PUT", "PATCH", "DELETE"];
/** A sensible starting point: reading for GET, permanent for DELETE, and asking for the rest. */
const START: Record<Method, Risk> = {
  GET: "read",
  POST: "send",
  PUT: "write",
  PATCH: "write",
  DELETE: "destructive",
};

/** "Look up an order" becomes "look_up_an_order", the form a model can call. */
export function toolName(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+|_+$/g, "")
    .slice(0, 40);
}

/** Names in braces, such as {order} in https://example.com/orders/{order}. */
export function placeholders(url: string): string[] {
  return [...new Set([...url.matchAll(/\{([a-z][a-z0-9_]*)\}/g)].map((m) => m[1] ?? ""))];
}

interface Row extends Required<Parameter> {
  id: number;
}

function Editor({ tool }: { tool?: RestToolOut }) {
  const navigate = useNavigate();
  const [name, setName] = useState(tool ? labelOf(tool.name) : "");
  const [description, setDescription] = useState(tool?.description ?? "");
  const [method, setMethod] = useState<Method>((tool?.method as Method) ?? "GET");
  const [url, setUrl] = useState(tool?.url ?? "");
  const [risk, setRisk] = useState<Risk>(tool?.risk ?? START.GET);
  const [rows, setRows] = useState<Row[]>(() =>
    (tool?.parameters ?? []).map((p, id) => ({
      id,
      type: "string",
      description: "",
      required: true,
      ...p,
    })),
  );
  const [headers, setHeaders] = useState(() => secretRows(tool?.header_names ?? []));
  const refresh = ["GET /rest-tools", "GET /tools"] as const;
  const add = useAct("POST /rest-tools", {
    quiet: true,
    done: "Tool added. Try it below.",
    refresh: [...refresh],
    onSuccess: (made) => void navigate(`/integrations/tools/${made.id}`, { replace: true }),
  });
  const change = useAct("PUT /rest-tools/{tool_id}", {
    quiet: true,
    done: "Saved",
    refresh: [...refresh],
    onSuccess: (saved) => setHeaders(secretRows(saved.header_names)),
  });
  const remove = useAct("DELETE /rest-tools/{tool_id}", {
    done: "Tool deleted",
    refresh: [...refresh],
    onSuccess: () => void navigate("/integrations", { replace: true }),
  });
  const error = (tool ? change : add).error;
  const errors = error instanceof ApiError ? error.fields : {};
  const missing = placeholders(url).filter((p) => !rows.some((r) => r.name === p));
  const update = (id: number, part: Partial<Row>) =>
    setRows(rows.map((row) => (row.id === id ? { ...row, ...part } : row)));
  const nextId = Math.max(-1, ...rows.map((r) => r.id)) + 1;
  const submit = () => {
    const all = [
      ...rows.filter((r) => r.name.trim()),
      ...missing.map((p) => ({
        name: p,
        type: "string" as const,
        description: "",
        required: true,
      })),
    ];
    const body: RestToolIn = {
      name: toolName(name),
      description,
      method,
      url: url.trim(),
      risk,
      headers: secretValues(headers),
      parameters: all.map(({ name: n, type, description: d, required }) => ({
        name: n.trim(),
        type,
        description: d,
        required,
      })),
    };
    setRows(all.map((p, id) => ({ ...p, id })));
    if (tool) change.mutate({ path: { tool_id: tool.id }, body });
    else add.mutate({ body });
  };
  return (
    <Page
      title={tool ? labelOf(tool.name) : "Add a tool"}
      back={BACK}
      narrow
      intro={
        tool ? undefined : "Turn one request to a web API into something your teammates can use."
      }
      actions={
        tool && (
          <Confirm
            title={`Delete ${labelOf(tool.name)}?`}
            text="Its stored header values are deleted and no teammate can use it anymore."
            action="Delete tool"
            onConfirm={() => remove.mutateAsync({ path: { tool_id: tool.id } })}
          >
            {(open) => <Button onClick={open}>Delete</Button>}
          </Confirm>
        )
      }
    >
      <form
        noValidate
        className="grid gap-9"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <div className="grid gap-5">
          <TextField
            label="Name"
            maxLength={40}
            value={name}
            error={errors["name"]}
            hint={name && `Teammates see it as ${toolName(name) || "nothing yet, use letters"}.`}
            onChange={(event) => setName(event.target.value)}
          />
          <TextArea
            label="What does it do, and when should it be used?"
            rows={2}
            maxLength={1000}
            value={description}
            error={errors["description"]}
            hint="The model chooses tools by this text, so be exact."
            onChange={(event) => setDescription(event.target.value)}
          />
        </div>
        <Section title="Request">
          <div className="grid gap-5">
            <div className="grid gap-5 sm:grid-cols-[8rem_minmax(0,1fr)]">
              <SelectField
                label="Method"
                value={method}
                onChange={(event) => {
                  const next = event.target.value as Method;
                  if (risk === START[method]) setRisk(START[next]);
                  setMethod(next);
                }}
              >
                {METHODS.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </SelectField>
              <TextField
                label="Address"
                type="url"
                spellCheck={false}
                placeholder="https://api.example.com/orders/{order}"
                value={url}
                error={errors["url"]}
                hint="Put parts that change in braces, like {order}."
                onChange={(event) => setUrl(event.target.value)}
              />
            </div>
            <SecretValues
              legend="Headers"
              hint="For example an API key. Values are stored encrypted and never shown again, not even to you."
              namePlaceholder="Authorization"
              rows={headers}
              onChange={setHeaders}
            />
            {errors["headers"] && <ErrorText>{errors["headers"]}</ErrorText>}
          </div>
        </Section>
        <Section title="What the teammate fills in">
          <div className="grid gap-4">
            <p className="max-w-[65ch] text-sm text-muted">
              Values that are not part of the address are sent{" "}
              {method === "GET" || method === "DELETE" ? "in the query" : "as JSON"}.
              {missing.length > 0 &&
                ` ${missing.map((p) => `{${p}}`).join(", ")} will be added by itself.`}
            </p>
            {rows.map((row) => (
              <Panel key={row.id} className="grid gap-4">
                <div className="flex items-end gap-2">
                  <TextField
                    label="Name"
                    className="min-w-0 flex-1"
                    placeholder="order"
                    spellCheck={false}
                    value={row.name}
                    onChange={(event) => update(row.id, { name: event.target.value })}
                  />
                  <SelectField
                    label="Kind"
                    className="w-32"
                    value={row.type}
                    onChange={(event) =>
                      update(row.id, { type: event.target.value as Row["type"] })
                    }
                  >
                    <option value="string">Text</option>
                    <option value="integer">Whole number</option>
                    <option value="number">Number</option>
                    <option value="boolean">Yes or no</option>
                  </SelectField>
                  <IconButton
                    icon={XIcon}
                    label={`Remove ${row.name || "this value"}`}
                    onClick={() => setRows(rows.filter((r) => r.id !== row.id))}
                  />
                </div>
                <TextField
                  label="Explanation"
                  optional
                  maxLength={300}
                  value={row.description}
                  onChange={(event) => update(row.id, { description: event.target.value })}
                />
                <Check
                  label="Must be filled in"
                  checked={row.required}
                  onChange={(event) => update(row.id, { required: event.target.checked })}
                />
              </Panel>
            ))}
            <div>
              <Button
                small
                icon={PlusIcon}
                onClick={() =>
                  setRows([
                    ...rows,
                    { id: nextId, name: "", type: "string", description: "", required: true },
                  ])
                }
              >
                Add a value
              </Button>
            </div>
            {errors["parameters"] && <ErrorText>{errors["parameters"]}</ErrorText>}
          </div>
        </Section>
        <Section title="How far does it reach?">
          <Choice
            legend="This decides when a teammate has to ask you first."
            value={risk}
            onChange={setRisk}
            options={RISK_ORDER.filter((r) => !["internal", "workspace"].includes(r)).map((r) => ({
              value: r,
              label: riskLabel(r),
              hint: riskText(r),
            }))}
          />
        </Section>
        <div className="grid gap-3">
          {error && <ErrorText>{error.message}</ErrorText>}
          <div>
            <Button
              look="primary"
              type="submit"
              busy={add.isPending || change.isPending}
              disabled={!toolName(name) || !description.trim() || !url.trim()}
            >
              {tool ? "Save changes" : "Add tool"}
            </Button>
          </div>
        </div>
      </form>
      {tool && <Try tool={tool} />}
    </Page>
  );
}

function Try({ tool }: { tool: RestToolOut }) {
  const [values, setValues] = useState<Values>({});
  const test = useAct("POST /rest-tools/{tool_id}/test", { quiet: true });
  const schema = {
    properties: Object.fromEntries(tool.parameters.map((p) => [p.name, p])),
    required: tool.parameters.filter((p) => p.required !== false).map((p) => p.name),
  };
  return (
    <Section title="Try it" className="mt-10">
      <Panel className="grid gap-4">
        <p className="max-w-[65ch] text-muted">
          This sends the saved request for real, with the values below.
        </p>
        <form
          noValidate
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            test.mutate({ path: { tool_id: tool.id }, body: { arguments: values } });
          }}
        >
          {tool.parameters.length > 0 && (
            <SchemaForm schema={schema} values={values} onChange={setValues} />
          )}
          <div>
            <Button type="submit" busy={test.isPending}>
              Send a {tool.method} request
            </Button>
          </div>
        </form>
        {test.error && <ErrorText>{test.error.message}</ErrorText>}
        {test.data && (
          <div role="status">
            <p className={test.data.ok ? "font-semibold text-ok" : "font-semibold text-bad"}>
              {test.data.ok ? "It works" : "It did not work"}
            </p>
            <pre className="mt-1.5 max-h-80 overflow-auto rounded-control bg-inset p-3 font-mono text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">
              {test.data.output}
            </pre>
          </div>
        )}
      </Panel>
    </Section>
  );
}
