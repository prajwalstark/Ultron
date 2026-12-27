import AxeBuilder from "@axe-core/playwright";
import type { AgentOut, AutomationOut, RestToolOut } from "../src/api/types";
import { type Api, expect, test } from "./app";

const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

/** Every page, in groups that prepare the content they show. */
const GROUPS: Record<string, (api: Api, lena: AgentOut) => Promise<string[]>> = {
  "chat and approvals": async (api, lena) => {
    await api.tool(lena, "remove_order");
    const chat = await api.chat(lena);
    await api.send("POST", `/conversations/${chat.id}/messages`, {
      content: "Please delete the old order D11",
    });
    const other = await api.chat(lena);
    await api.send("POST", `/conversations/${other.id}/messages`, { content: "Hello there" });
    await expect
      .poll(async () => (await api.send<object[]>("GET", "/approvals")).length)
      .toBeGreaterThan(0);
    return ["/", "/chat", `/chat/${chat.id}`, `/chat/${other.id}`, "/approvals"];
  },
  "tasks and teammates": async (api, lena) => {
    const asks = await api.task(lena, "Which color should the banner have?");
    const done = await api.task(lena, "Write the launch notes for Ibis");
    return [
      "/tasks",
      `/tasks/${asks.id}`,
      `/tasks/${done.id}`,
      "/teammates",
      "/teammates/new",
      "/teammates/new?role=software_engineer",
      ...["", "/access", "/memory", "/history"].map((tab) => `/teammates/${lena.id}${tab}`),
    ];
  },
  "automations and activity": async (api, lena) => {
    const automation = await api.send<AutomationOut>("POST", "/automations", {
      name: "Morning plan",
      kind: "schedule",
      prompt: "Plan the day",
      agent_id: lena.id,
      config: { mode: "weekly", weekdays: [1, 2, 3], time: "08:00", timezone: "Europe/Berlin" },
    });
    return [
      "/automations",
      "/automations/new",
      ...["schedule", "email", "github", "webhook", "internal"].map(
        (kind) => `/automations/new?when=${kind}`,
      ),
      `/automations/${automation.id}`,
      "/activity",
    ];
  },
  "integrations and settings": async (api, lena) => {
    await api.tool(lena, "post_update");
    const [tool] = await api.send<RestToolOut[]>("GET", "/rest-tools");
    return [
      "/integrations",
      "/integrations/gmail",
      "/integrations/telegram",
      "/integrations/tools/new",
      `/integrations/tools/${tool?.id}`,
      "/mcp",
      ...["account", "models", "projects", "memory", "security", "people", "system"].map(
        (tab) => `/settings/${tab}`,
      ),
      "/nowhere",
    ];
  },
};

for (const [name, prepare] of Object.entries(GROUPS))
  test(`${name} are accessible and fit, in both themes`, async ({ page, api }) => {
    test.setTimeout(90_000);
    const paths = await prepare(api, await api.agent("Lena", { can_delegate: true }));
    const problems: string[] = [];
    for (const path of paths) {
      await page.emulateMedia({ colorScheme: "light" });
      await page.goto(path);
      await expect(page.getByRole("heading").first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      const extra = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      if (extra > 0) problems.push(`${path} is ${extra}px too wide`);
      const light = await new AxeBuilder({ page }).withTags(RULES).analyze();
      await page.emulateMedia({ colorScheme: "dark" });
      // Only the colors differ in the dark theme.
      const dark = await new AxeBuilder({ page }).withRules("color-contrast").analyze();
      for (const [theme, { violations }] of Object.entries({ light, dark }))
        for (const { id, nodes } of violations)
          for (const { target, failureSummary } of nodes)
            problems.push(`${path} (${theme}): ${id} at ${target}\n${failureSummary}`);
    }
    expect(problems).toEqual([]);
  });

test("without motion, the whole page changes its theme at once", async ({ page, api }) => {
  const done = await api.task(await api.agent("Mina"), "Write the launch notes for Ibis");
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto(`/tasks/${done.id}`);
  await page.waitForLoadState("networkidle");
  const colors = () =>
    page.evaluate(() =>
      [...document.querySelectorAll("body *")].map((element) => {
        const { color, backgroundColor } = getComputedStyle(element);
        return `${element.tagName} ${color} on ${backgroundColor}`;
      }),
    );
  const light = await colors();
  await page.emulateMedia({ colorScheme: "dark" });
  const first = await colors();
  await page.waitForTimeout(500);
  expect(first).toEqual(await colors());
  expect(first).not.toEqual(light);
});
