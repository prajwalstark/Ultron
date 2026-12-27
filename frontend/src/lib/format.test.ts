import { describe, expect, it } from "vitest";
import {
  ago,
  count,
  dayOf,
  describeSchedule,
  describeTrigger,
  deviceName,
  duration,
  list,
  size,
} from "./format";

const now = Date.parse("2026-03-10T12:00:00Z");
/** The part of a text before the time zone or the clock style, which depend on the machine. */
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;

describe("ago", () => {
  it("counts in the largest full unit", () => {
    expect(ago("2026-03-10T11:58:30Z", now)).toMatch(/1 (min|minute)/);
    expect(ago("2026-03-10T09:10:00Z", now)).toMatch(/2 (hr|hour)/);
  });
  it("does not count seconds", () => {
    expect(ago("2026-03-10T11:59:40Z", now)).toBe("just now");
  });
  it("accepts a clock that is slightly ahead", () => {
    expect(ago("2026-03-10T12:00:02Z", now)).toBe("just now");
  });
});

describe("dayOf", () => {
  it("names today and yesterday", () => {
    const noon = new Date(2026, 2, 10, 12);
    expect(dayOf(new Date(2026, 2, 10, 1).toISOString(), noon)).toBe("Today");
    expect(dayOf(new Date(2026, 2, 9, 23).toISOString(), noon)).toBe("Yesterday");
    expect(dayOf(new Date(2026, 2, 8, 23).toISOString(), noon)).not.toMatch(/day$/i);
  });
});

describe("small texts", () => {
  it("counts one and many", () => {
    expect(count(1, "task")).toBe("1 task");
    expect(count(0, "task")).toBe("0 tasks");
    expect(count(2, "person", "people")).toBe("2 people");
  });
  it("joins names", () => {
    expect(list([])).toBe("");
    expect(list(["Ada"])).toBe("Ada");
    expect(list(["Ada", "Noor", "Theo"])).toMatch(/^Ada, Noor,? and Theo$/);
  });
  it("shows sizes in the unit people know from their computer", () => {
    expect(size(512)).toMatch(/^512/);
    expect(size(1_400_000_000)).toMatch(/^1\.4 GB$/);
  });
  it("shows how long something took", () => {
    expect(duration("2026-03-10T12:00:00Z", "2026-03-10T12:01:05Z")).toMatch(/1 ?m/);
  });
});

describe("describeSchedule", () => {
  it("calls Monday to Friday weekdays, in any order", () => {
    expect(
      describeSchedule({
        mode: "weekly",
        weekdays: [5, 1, 3, 2, 4],
        time: "08:00",
        timezone: zone,
      }),
    ).toMatch(/^Every weekday at 0?8:00/);
  });
  it("puts Sunday last", () => {
    expect(
      describeSchedule({ mode: "weekly", weekdays: [0, 6], time: "08:00", timezone: zone }),
    ).toMatch(/^Every Saturday and Sunday at/);
  });
  it("names the time zone only when it is a different one", () => {
    const other = zone === "Asia/Tokyo" ? "Europe/Berlin" : "Asia/Tokyo";
    const text = (timezone: string) => describeSchedule({ mode: "daily", time: "08:00", timezone });
    expect(text(zone)).not.toContain("(");
    expect(text(other)).toContain(`(${other})`);
  });
});

describe("describeTrigger", () => {
  it("lists the conditions of an email trigger", () => {
    expect(
      describeTrigger({
        kind: "email",
        config: { from: "ana@example.com", subject: "invoice", important_only: false },
      }),
    ).toBe("On new email from ana@example.com about “invoice”");
  });
  it("survives a configuration it does not know", () => {
    expect(describeTrigger({ kind: "github", config: { repo: 5 } })).toBe(
      "On an event in a repository",
    );
  });
});

describe("deviceName", () => {
  it.each([
    [
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0",
      "Edge on Windows",
    ],
    [
      "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.0 Mobile/15E148 Safari/604.1",
      "Safari on iPhone",
    ],
    [
      "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Mobile Safari/537.36",
      "Chrome on Android",
    ],
    ["curl/8.9.1", "curl/8.9.1"],
    ["", "Unknown device"],
  ])("reads %s", (agent, name) => {
    expect(deviceName(agent)).toBe(name);
  });
});
