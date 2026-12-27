import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { LOG } from "./places";

test("the server had no errors while the tests ran", () => {
  const log = readFileSync(LOG, "utf8");
  expect(log.length, "the log is empty, so nothing was checked").toBeGreaterThan(100);
  const bad = log.split("\n").filter((line) => /Traceback|\bERROR\b|\bCRITICAL\b/.test(line));
  expect(bad).toEqual([]);
});
