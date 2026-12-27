import { WarningCircleIcon } from "@phosphor-icons/react";
import { type ComponentProps, type ReactNode, useId } from "react";
import { cx } from "../lib/cx";

const CONTROL = cx(
  "w-full rounded-control border border-control bg-surface px-3 text-ink placeholder:text-muted",
  "disabled:bg-inset disabled:text-muted aria-invalid:border-bad aria-invalid:border-2",
);

interface FieldProps {
  label: string;
  hint?: ReactNode;
  error?: string | undefined;
  /** Shown after the label of fields that may stay empty. */
  optional?: boolean;
  className?: string | undefined;
  children: (props: {
    id: string;
    "aria-describedby": string | undefined;
    "aria-invalid": true | undefined;
  }) => ReactNode;
}

/** A label, a control, a hint and an error, connected for screen readers. */
export function Field({ label, hint, error, optional = false, className, children }: FieldProps) {
  const id = useId();
  const about = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div className={cx("grid content-start gap-1.5", className)}>
      <label htmlFor={id} className="font-semibold">
        {label}
        {optional && <span className="font-normal text-muted"> (optional)</span>}
      </label>
      {children({
        id,
        "aria-describedby": about || undefined,
        "aria-invalid": error ? true : undefined,
      })}
      {hint && (
        <div id={`${id}-hint`} className="max-w-prose text-sm text-muted">
          {hint}
        </div>
      )}
      <ErrorText id={`${id}-error`}>{error}</ErrorText>
    </div>
  );
}

export function ErrorText({ id, children }: { id?: string; children: ReactNode }) {
  if (!children) return null;
  return (
    <p id={id} role="alert" className="flex items-start gap-1.5 text-sm font-medium text-bad">
      <WarningCircleIcon size={18} weight="fill" className="mt-px shrink-0" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}

type Shared = Omit<FieldProps, "children">;
type Bare<T extends "input" | "textarea" | "select"> = Omit<ComponentProps<T>, "className" | "id">;

export function TextField({
  label,
  hint,
  error,
  optional,
  className,
  ...rest
}: Shared & Bare<"input">) {
  return (
    <Field {...{ label, hint, error, className }} optional={optional ?? false}>
      {(ids) => (
        <input
          type="text"
          {...rest}
          {...ids}
          className={cx(CONTROL, "h-11 md:h-10 pointer-coarse:h-11")}
        />
      )}
    </Field>
  );
}

export function TextArea({
  label,
  hint,
  error,
  optional,
  className,
  mono,
  ...rest
}: Shared & Bare<"textarea"> & { mono?: boolean }) {
  return (
    <Field {...{ label, hint, error, className }} optional={optional ?? false}>
      {(ids) => (
        <textarea
          rows={4}
          {...rest}
          {...ids}
          className={cx(
            CONTROL,
            "field-sizing-content max-h-[70vh] min-h-20 resize-y py-2",
            mono && "font-mono text-sm",
          )}
        />
      )}
    </Field>
  );
}

export function SelectField({
  label,
  hint,
  error,
  optional,
  className,
  children,
  ...rest
}: Shared & Bare<"select">) {
  return (
    <Field {...{ label, hint, error, className }} optional={optional ?? false}>
      {(ids) => (
        <select {...rest} {...ids} className={cx(CONTROL, "h-11 pr-8 md:h-10 pointer-coarse:h-11")}>
          {children}
        </select>
      )}
    </Field>
  );
}

interface CheckProps extends Omit<ComponentProps<"input">, "type" | "children" | "className"> {
  label: ReactNode;
  hint?: ReactNode;
}

export function Check({ label, hint, ...rest }: CheckProps) {
  const id = useId();
  return (
    <div className="flex items-start gap-3">
      <input
        {...rest}
        id={id}
        type="checkbox"
        aria-describedby={hint ? `${id}-hint` : undefined}
        className="mt-0.5 size-5 shrink-0 accent-(--accent) pointer-coarse:size-6"
      />
      <div>
        <label htmlFor={id} className="cursor-pointer">
          {label}
        </label>
        {hint && (
          <div id={`${id}-hint`} className="text-sm text-muted">
            {hint}
          </div>
        )}
      </div>
    </div>
  );
}

interface SwitchProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  /** Show the label next to the switch. Without it, the label is only read aloud. */
  showLabel?: boolean;
}

export function Switch({
  label,
  checked,
  onChange,
  disabled = false,
  showLabel = false,
}: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="inline-flex min-h-11 shrink-0 items-center gap-2.5 disabled:cursor-not-allowed disabled:opacity-55 md:min-h-9"
    >
      <span
        aria-hidden="true"
        className={cx(
          "flex h-6 w-10 items-center rounded-full border-2 px-0.5 transition-colors duration-100",
          checked
            ? "justify-end border-accent bg-accent"
            : "justify-start border-control bg-surface",
        )}
      >
        <span className={cx("size-4 rounded-full", checked ? "bg-surface" : "bg-control")} />
      </span>
      {showLabel && <span>{label}</span>}
    </button>
  );
}

interface ChoiceProps<T extends string> {
  legend: string;
  hideLegend?: boolean;
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: string; hint?: ReactNode; disabled?: boolean }[];
  /** Side by side for short labels, stacked when the options need explaining. */
  inline?: boolean;
}

/** Pick one of a few options that are all visible. */
export function Choice<T extends string>({
  legend,
  hideLegend = false,
  value,
  onChange,
  options,
  inline = false,
}: ChoiceProps<T>) {
  const name = useId();
  return (
    <fieldset>
      <legend className={cx("mb-1.5 font-semibold", hideLegend && "sr-only")}>{legend}</legend>
      <div className={inline ? "flex flex-wrap gap-2" : "grid gap-2"}>
        {options.map((option) => (
          <label
            key={option.value}
            className={cx(
              "flex cursor-pointer items-start gap-3 rounded-control border bg-surface px-3 py-2.5 has-disabled:cursor-not-allowed has-disabled:opacity-60",
              "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent",
              value === option.value
                ? "border-accent bg-accent-soft"
                : "border-control hover:bg-hover",
            )}
          >
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={value === option.value}
              disabled={option.disabled}
              onChange={() => onChange(option.value)}
              className="mt-1 size-4 shrink-0 accent-(--accent) outline-none"
            />
            <span>
              <span className={cx(Boolean(option.hint) && "font-semibold")}>{option.label}</span>
              {option.hint && <span className="block text-sm text-muted">{option.hint}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
