import { CircleNotchIcon, type Icon } from "@phosphor-icons/react";
import type { ComponentProps, ReactNode } from "react";
import { Link, type LinkProps } from "react-router";
import { cx } from "../lib/cx";

type Look = "primary" | "signal" | "outline" | "quiet" | "danger";

const LOOKS: Record<Look, string> = {
  primary: "bg-primary text-on-primary hover:bg-primary-hover",
  signal: "bg-signal text-on-signal hover:bg-signal-hover",
  outline: "border border-control bg-surface hover:bg-hover",
  quiet: "hover:bg-hover",
  danger: "border border-bad bg-surface text-bad hover:bg-bad-soft",
};

export function buttonClass(look: Look = "outline", small = false, className?: string): string {
  return cx(
    "inline-flex shrink-0 items-center justify-center gap-2 rounded-control font-semibold whitespace-nowrap",
    "transition-colors duration-100 disabled:cursor-not-allowed disabled:opacity-55",
    small ? "min-h-9 px-3 text-sm pointer-coarse:min-h-11" : "min-h-11 px-4 md:min-h-10",
    LOOKS[look],
    className,
  );
}

interface ButtonProps extends ComponentProps<"button"> {
  look?: Look;
  small?: boolean;
  icon?: Icon | undefined;
  busy?: boolean;
}

export function Button({
  look = "outline",
  small = false,
  icon: Mark,
  busy = false,
  className,
  children,
  disabled,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={buttonClass(look, small, className)}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...rest}
    >
      {busy ? (
        <CircleNotchIcon size={18} className="animate-spin" aria-hidden="true" />
      ) : (
        Mark && <Mark size={18} aria-hidden="true" />
      )}
      {children}
    </button>
  );
}

interface ButtonLinkProps extends LinkProps {
  look?: Look;
  small?: boolean;
  icon?: Icon | undefined;
}

export function ButtonLink({
  look = "outline",
  small = false,
  icon: Mark,
  className,
  children,
  ...rest
}: ButtonLinkProps & { className?: string; children: ReactNode }) {
  return (
    <Link className={buttonClass(look, small, className)} {...rest}>
      {Mark && <Mark size={18} aria-hidden="true" />}
      {children}
    </Link>
  );
}

interface IconButtonProps extends Omit<ComponentProps<"button">, "aria-label"> {
  icon: Icon;
  label: string;
  size?: number;
}

/** A button that shows only an icon. The label is read aloud and appears on hover. */
export function IconButton({ icon: Mark, label, size = 20, className, ...rest }: IconButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cx(
        "inline-grid size-11 shrink-0 place-items-center rounded-control text-muted transition-colors duration-100",
        "hover:bg-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-50 md:size-9 pointer-coarse:size-11",
        className,
      )}
      {...rest}
    >
      <Mark size={size} aria-hidden="true" />
    </button>
  );
}
