import { ArrowClockwiseIcon, CaretLeftIcon, type Icon } from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { messageOf } from "../api/client";
import { cx } from "../lib/cx";
import { ago, dateTime } from "../lib/format";
import { useNow, useTitle } from "../lib/hooks";
import { Button } from "./button";

interface PageProps {
  title: string;
  /** Shown instead of the title, for example with a flag. The title still names the browser tab. */
  heading?: ReactNode;
  intro?: ReactNode;
  back?: { to: string; label: string };
  actions?: ReactNode;
  narrow?: boolean;
  children: ReactNode;
}

export function Page({
  title,
  heading,
  intro,
  back,
  actions,
  narrow = false,
  children,
}: PageProps) {
  useTitle(title);
  return (
    <div
      className={cx(
        "mx-auto w-full px-4 pt-5 pb-16 md:px-8 md:pt-8",
        narrow ? "max-w-3xl" : "max-w-6xl",
      )}
    >
      {back && (
        <Link
          to={back.to}
          className="-ml-1 mb-1 inline-flex min-h-9 items-center gap-1 rounded-control pr-2 text-sm font-medium text-muted hover:text-ink"
        >
          <CaretLeftIcon size={16} aria-hidden="true" />
          {back.label}
        </Link>
      )}
      <header className="mb-6 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-72">
          <h1 className="text-2xl">{heading ?? title}</h1>
          {intro && <div className="mt-1.5 max-w-[65ch] text-muted">{intro}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

interface SectionProps {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Section({ title, aside, children, className }: SectionProps) {
  return (
    <section className={className}>
      <div className="mb-2.5 flex min-h-9 items-center justify-between gap-3">
        <h2 className="text-lg">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** A surface that holds rows separated by lines. */
export function Rows({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <ul className={cx("divide-y overflow-hidden rounded-panel border bg-surface", className)}>
      {children}
    </ul>
  );
}

export function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cx("rounded-panel border bg-surface p-4 md:p-5", className)}>{children}</div>
  );
}

export function TextLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="font-medium text-accent underline underline-offset-2 hover:no-underline"
    >
      {children}
    </Link>
  );
}

interface EmptyProps {
  icon: Icon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}

/** What to show when there is nothing yet: what belongs here, and how to start. */
export function Empty({ icon: Mark, title, children, action }: EmptyProps) {
  return (
    <div className="grid justify-items-start gap-3 rounded-panel border border-dashed border-control px-5 py-8 md:px-8">
      <Mark size={32} weight="duotone" className="text-muted" aria-hidden="true" />
      <div>
        <h2 className="text-lg">{title}</h2>
        {children && <div className="mt-1 max-w-[60ch] text-muted">{children}</div>}
      </div>
      {action}
    </div>
  );
}

/** Shown when loading failed, with a way to try again. */
export function Failed({ error, retry }: { error: unknown; retry?: () => unknown }) {
  return (
    <div
      role="alert"
      className="grid justify-items-start gap-3 rounded-panel border border-bad bg-bad-soft p-4"
    >
      <p>{messageOf(error)}</p>
      {retry && (
        <Button small icon={ArrowClockwiseIcon} onClick={() => void retry()}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div role="status" className="overflow-hidden rounded-panel border bg-surface">
      <span className="sr-only">Loading</span>
      {Array.from({ length: rows }, (_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the rows are identical placeholders
        <div key={i} className="flex items-center gap-3 border-b p-4 last:border-b-0">
          <div className="size-7 animate-pulse rounded-flag bg-hover" />
          <div className="grid flex-1 gap-2">
            <div className="h-3.5 w-2/5 animate-pulse rounded-control bg-hover" />
            <div className="h-3 w-3/5 animate-pulse rounded-control bg-inset" />
          </div>
        </div>
      ))}
    </div>
  );
}

interface AsyncProps<T> {
  query: { data: T | undefined; error: unknown; refetch: () => unknown };
  rows?: number;
  children: (data: T) => ReactNode;
}

/** Loading, failure or content. Old data stays visible when a refresh fails. */
export function Loaded<T>({ query, rows = 4, children }: AsyncProps<T>) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (query.error) return <Failed error={query.error} retry={query.refetch} />;
  return <Loading rows={rows} />;
}

export function Time({ at, className }: { at: string; className?: string }) {
  const now = useNow();
  return (
    <time dateTime={at} title={dateTime(at)} className={className}>
      {ago(at, now)}
    </time>
  );
}

/** Tabs that are links, so each view has its own address. */
export function TabLinks({
  label,
  items,
}: {
  label: string;
  items: {
    to: string;
    label: string;
    count?: number | undefined;
    current: boolean;
    signal?: boolean;
  }[];
}) {
  return (
    <nav aria-label={label} className="-mx-4 mb-5 overflow-x-auto px-4 md:mx-0 md:px-0">
      <ul className="flex min-w-max gap-1 border-b">
        {items.map((item) => (
          <li key={item.to}>
            <Link
              to={item.to}
              aria-current={item.current ? "page" : undefined}
              className={cx(
                "-mb-px flex min-h-11 items-center gap-2 border-b-2 px-3 whitespace-nowrap",
                item.current
                  ? "border-ink font-semibold"
                  : "border-transparent text-muted hover:border-control hover:text-ink",
              )}
            >
              {item.label}
              {item.count !== undefined && item.count > 0 && (
                <span
                  className={cx(
                    "rounded-full px-1.5 text-xs font-semibold tabular-nums",
                    item.signal ? "bg-signal text-on-signal" : "bg-hover text-ink",
                  )}
                >
                  {item.count}
                </span>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
