import type { AutomationOut, ScheduleConfig, TaskOut } from "../api/types";

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto", style: "long" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000],
  ["month", 2_592_000],
  ["week", 604_800],
  ["day", 86_400],
  ["hour", 3_600],
  ["minute", 60],
];

export function ago(iso: string, now = Date.now()): string {
  const seconds = (new Date(iso).getTime() - now) / 1000;
  for (const [unit, size] of UNITS)
    if (Math.abs(seconds) >= size) return relative.format(Math.trunc(seconds / size), unit);
  return seconds > 5 ? "in a moment" : "just now";
}

export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

/** "Today", "Yesterday" or a date, for headings above lists. */
export function dayOf(iso: string, now = new Date()): string {
  const day = new Date(iso);
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(now) - start(day)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return day.toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    ...(day.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

export function duration(from: string, to: string | null): string {
  const seconds = Math.max(
    0,
    Math.round(((to ? Date.parse(to) : Date.now()) - Date.parse(from)) / 1000),
  );
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  return `${Math.floor(seconds / 3600)} h ${Math.floor((seconds % 3600) / 60)} min`;
}

export function size(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`;
  const units = ["kB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = -1;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

/** "Ada", "Ada and Theo", "Ada, Theo and Mira". */
export function list(items: string[]): string {
  return new Intl.ListFormat(undefined, { type: "conjunction" }).format(items);
}

export const WEEKDAYS = [
  "Sunday",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
] as const;

/** "17:05" the way this device writes times. */
export function timeOfDay(time: string): string {
  const [hour = 0, minute = 0] = time.split(":").map(Number);
  return new Date(2000, 0, 1, hour, minute).toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });
}

export function describeSchedule(config: Partial<ScheduleConfig>): string {
  const raw = config.time ?? "09:00";
  const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const elsewhere = config.timezone && config.timezone !== here;
  const time = `${timeOfDay(raw)}${elsewhere ? ` (${config.timezone?.replace(/_/g, " ")})` : ""}`;
  switch (config.mode) {
    case "hourly":
      return `Every hour at ${raw.slice(3)} past`;
    case "daily":
      return `Every day at ${time}`;
    case "weekly": {
      const days = [...(config.weekdays ?? [])].sort((a, b) => ((a + 6) % 7) - ((b + 6) % 7));
      if (days.join() === "1,2,3,4,5") return `Every weekday at ${time}`;
      return `Every ${list(days.map((d) => WEEKDAYS[d] ?? ""))} at ${time}`;
    }
    case "monthly":
      return `On day ${config.day ?? 1} of each month at ${time}`;
    case "once":
      return config.at ? `Once, on ${dateTime(config.at)}` : "Once";
    case "cron":
      return `Cron ${config.cron ?? ""}`;
    default:
      return "On a schedule";
  }
}

const GITHUB: Record<string, string> = {
  issue_opened: "a new issue",
  pull_request_opened: "a new pull request",
  review_requested: "a review request",
  ci_failed: "a failed CI run",
  push: "a push",
};
const INTERNAL: Record<string, string> = {
  "task.created": "a task is created",
  "task.completed": "a task is completed",
  "task.failed": "a task fails",
  "approval.requested": "a teammate asks for approval",
};

/** What starts an automation, in words. */
export function describeTrigger(automation: Pick<AutomationOut, "kind" | "config">): string {
  const { kind, config } = automation;
  const text = (name: string) => (typeof config[name] === "string" ? config[name] : "");
  switch (kind) {
    case "schedule":
      return describeSchedule(config as Partial<ScheduleConfig>);
    case "email": {
      const parts = [
        text("from") && `from ${text("from")}`,
        text("subject") && `about “${text("subject")}”`,
      ].filter(Boolean);
      return `On ${config["important_only"] ? "important" : "new"} email ${parts.join(" ")}`.trim();
    }
    case "github":
      return `On ${GITHUB[text("event")] ?? "an event"} in ${text("repo") || "a repository"}`;
    case "webhook":
      return "When its web address is called";
    default:
      return `When ${INTERNAL[text("event")] ?? "something happens"}`;
  }
}

/** The step a teammate is on, or the best description there is. */
export function currentStep(task: TaskOut): string {
  const step = task.plan.find((s) => s.status === "in_progress");
  return step?.title ?? task.status_reason;
}

const BROWSERS: [RegExp, string][] = [
  [/Edg\//, "Edge"],
  [/OPR\//, "Opera"],
  [/Firefox\/|FxiOS\//, "Firefox"],
  [/Chrome\/|CriOS\//, "Chrome"],
  [/Safari\//, "Safari"],
];
const SYSTEMS: [RegExp, string][] = [
  [/iPhone/, "iPhone"],
  [/iPad/, "iPad"],
  [/Android/, "Android"],
  [/Windows/, "Windows"],
  [/Mac OS X/, "Mac"],
  [/CrOS/, "ChromeOS"],
  [/Linux/, "Linux"],
];

/** "Firefox on Windows" from what a browser says about itself. */
export function deviceName(agent: string): string {
  const browser = BROWSERS.find(([pattern]) => pattern.test(agent))?.[1];
  const system = SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1];
  if (browser && system) return `${browser} on ${system}`;
  return browser ?? system ?? (agent.slice(0, 80) || "Unknown device");
}
