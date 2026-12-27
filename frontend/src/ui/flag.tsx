import type { ReactElement } from "react";
import type { AgentOut, Avatar } from "../api/types";
import { cx } from "../lib/cx";

export type Pattern = NonNullable<Avatar["symbol"]>;
export type FlagColor = NonNullable<Avatar["color"]>;

export const COLORS: FlagColor[] = [
  "indigo",
  "sky",
  "teal",
  "green",
  "violet",
  "rose",
  "orange",
  "slate",
];

/** The white part of each flag, on a 24 by 24 square of the teammate's color. */
const PATTERNS: Record<Pattern, ReactElement> = {
  halves: <path d="M12 0h12v24H12z" />,
  stripes: <path d="M0 4.8h24v4.8H0zM0 14.4h24v4.8H0z" />,
  cross: <path d="M9 0h6v9h9v6h-9v9H9v-9H0V9h9z" />,
  disc: <circle cx="12" cy="12" r="6.5" />,
  diamond: <path d="M12 2.5 21.5 12 12 21.5 2.5 12z" />,
  saltire: (
    <path d="M0 0h4.5L12 7.5 19.5 0H24v4.5L16.5 12l7.5 7.5V24h-4.5L12 16.5 4.5 24H0v-4.5L7.5 12 0 4.5z" />
  ),
  corner: <path d="M24 0v24H0z" />,
  pennant: <path d="M0 0h24v24H0V0l18 12L0 24z" />,
};
export const PATTERN_NAMES = Object.keys(PATTERNS) as Pattern[];

interface FlagProps {
  avatar: Avatar;
  size?: number;
  className?: string | undefined;
}

/** A teammate's signal flag. Always shown next to the name, so it has no text of its own. */
export function Flag({ avatar, size = 28, className }: FlagProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      aria-hidden="true"
      className={cx("shrink-0 rounded-flag", className)}
    >
      <rect width="24" height="24" fill={`var(--flag-${avatar.color ?? "indigo"})`} />
      <g fill="#fff">{PATTERNS[avatar.symbol ?? "halves"]}</g>
      <rect
        x="0.5"
        y="0.5"
        width="23"
        height="23"
        rx="1.5"
        fill="none"
        stroke="var(--ink)"
        strokeOpacity="0.18"
      />
    </svg>
  );
}

const PRESENCE: Record<AgentOut["status"], { label: string; dot: string }> = {
  working: { label: "Working", dot: "bg-accent animate-pulse" },
  waiting: { label: "Needs you", dot: "bg-signal" },
  paused: { label: "Paused", dot: "border-2 border-control" },
  idle: { label: "Ready", dot: "bg-ok" },
};

export function presenceOf(agent: AgentOut): string {
  return PRESENCE[agent.status].label;
}

/** The flag with a small mark for what the teammate is doing. */
export function PresenceFlag({ agent, size = 28 }: { agent: AgentOut; size?: number }) {
  return (
    <span className="relative shrink-0">
      <Flag avatar={agent.avatar} size={size} className={cx(agent.paused && "opacity-50")} />
      <span
        aria-hidden="true"
        className="absolute -right-1 -bottom-1 grid size-3 place-items-center rounded-full bg-surface"
      >
        <span className={cx("block size-2 rounded-full", PRESENCE[agent.status].dot)} />
      </span>
    </span>
  );
}
