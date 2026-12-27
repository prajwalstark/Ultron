import { resolve } from "node:path";
import type { AutomationOut } from "../src/api/types";
import { expect, received, test } from "./app";
import { MODEL } from "./places";

test.describe("chat", () => {
  test("an answer appears while it is written and can be continued after a stop", async ({
    page,
    api,
  }) => {
    const ada = await api.agent("Ada");
    await page.goto(`/chat?with=${ada.id}`);
    const field = page.getByRole("textbox", { name: "Message to Ada" });
    await field.fill("Take your time with this");
    await field.press("Enter");
    const talk = page.getByRole("log");
    await expect(talk).toContainText("one two three one two three");
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await expect(talk).toContainText("You stopped this reply.");
    await expect(talk).toContainText("one two three");
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("button", { name: "Stop", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await expect(talk).toContainText("You stopped this reply.");
  });

  test("the text of a teammate cannot run code in the page", async ({ page, api }) => {
    const chat = await api.chat(await api.agent("Eve"));
    await page.goto(`/chat/${chat.id}`);
    await page.getByRole("textbox", { name: "Message to Eve" }).fill("Show me dangerous html");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("log")).toContainText("<script>");
    expect(await page.evaluate(() => Reflect.get(window, "pwned"))).toBeUndefined();
    await expect(page.getByRole("log").locator("img, script")).toHaveCount(0);
  });

  test("a mention decides who answers in a group", async ({ page, api }) => {
    const chat = await api.chat(await api.agent("Iris"), await api.agent("Jonas"));
    await page.goto(`/chat/${chat.id}`);
    const field = page.getByRole("textbox", { name: "Message to Iris and Jonas" });
    await field.pressSequentially("Hello @jo");
    await expect(page.getByRole("option", { name: /Jonas/ })).toBeVisible();
    await field.press("Enter");
    await expect(field).toHaveValue(/^Hello @jonas\S* $/);
    await field.pressSequentially("are you there?");
    await field.press("Enter");
    const talk = page.getByRole("log");
    await expect(talk).toContainText("Plan the work");
    await expect(talk.getByRole("heading", { name: "Jonas" })).toHaveCount(1);
    await expect(talk.getByRole("heading", { name: "Iris" })).toHaveCount(0);
  });

  test("a file can be sent along", async ({ page, api }) => {
    const chat = await api.chat(await api.agent("Kai"));
    await page.goto(`/chat/${chat.id}`);
    await page.locator('input[type="file"]').setInputFiles({
      name: "numbers.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("month,sales\nMay,12\n"),
    });
    await expect(page.getByText("numbers.csv")).toBeVisible();
    await page.getByRole("textbox", { name: "Message to Kai" }).fill("Hello, look at this");
    await page.getByRole("button", { name: "Send" }).click();
    const sent = page.getByRole("log").getByRole("link", { name: /numbers\.csv/ });
    const [download] = await Promise.all([page.waitForEvent("download"), sent.click()]);
    expect(download.suggestedFilename()).toBe("numbers.csv");
  });
});

test.describe("approvals", () => {
  test("nothing is deleted before the person approves", async ({ page, api }) => {
    const mia = await api.agent("Mia");
    await api.tool(mia, "remove_order");
    const chat = await api.chat(mia);
    await page.goto(`/chat/${chat.id}`);
    await page.getByRole("textbox", { name: /Message/ }).fill("Please delete the old order A77");
    await page.getByRole("button", { name: "Send" }).click();
    const card = page.getByRole("article").filter({ hasText: "Mia wants to" });
    await expect(card).toContainText("A77");
    await expect(card).toContainText("Permanent");
    expect(await received("A77")).toEqual([]);
    await card.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(page.getByRole("log")).toContainText("Order A77 is deleted.");
    expect(await received("A77")).toMatchObject([{ method: "DELETE" }]);
  });

  test("a rejected action never happens, and the teammate says so", async ({ page, api }) => {
    const nils = await api.agent("Nils");
    await api.tool(nils, "remove_order");
    const chat = await api.chat(nils);
    await page.goto(`/chat/${chat.id}`);
    await page.getByRole("textbox", { name: /Message/ }).fill("Please delete the old order B88");
    await page.getByRole("button", { name: "Send" }).click();
    await page.getByRole("button", { name: "Reject" }).click();
    await page.getByLabel(/instead/).fill("Keep it for the audit");
    await page.getByRole("button", { name: "Reject action" }).click();
    await expect(page.getByRole("log")).toContainText("so the order stays");
    expect(await received("B88")).toEqual([]);
  });

  test("a changed action runs with the changes", async ({ page, api }) => {
    const olga = await api.agent("Olga");
    await api.tool(olga, "post_update");
    const task = await api.task(olga, "Announce the release Falcon in the news channel");
    await page.goto("/approvals");
    const card = page.getByRole("article").filter({ hasText: "Version Falcon is out." });
    await card.getByRole("button", { name: "Edit first" }).click();
    // The card no longer shows the text once it is in a field.
    await page.getByLabel("Text", { exact: true }).fill("Falcon has landed.");
    await page.getByRole("button", { name: "Approve with changes" }).click();
    await page.goto(`/tasks/${task.id}`);
    await expect(page.getByText("Completed", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "What actually happened" })).toBeVisible();
    const [post] = await received("Falcon");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      channel: "news",
      text: "Falcon has landed.",
    });
  });
});

test.describe("tasks", () => {
  test("a task ends with a report and the file it made", async ({ page, api }) => {
    await api.agent("Pia");
    await page.goto("/tasks");
    await page.getByRole("main").getByRole("button", { name: "New task" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("What should get done?").fill("Write the launch notes for Kite");
    await dialog.getByLabel("Teammate").selectOption({ label: "Pia, helper" });
    await dialog.getByRole("button", { name: "Start task" }).click();
    await expect(page).toHaveURL(/\/tasks\/\w{32}$/);
    await expect(page.getByText("Completed", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("main")).toContainText("Three open questions");
    await expect(page.getByText("notes.md").first()).toBeVisible();
  });

  test("a question waits for its answer and then the work goes on", async ({ page, api }) => {
    const task = await api.task(await api.agent("Quinn"), "Which color should the banner have?");
    await page.goto(`/tasks/${task.id}`);
    await expect(page.getByRole("main")).toContainText("Should the banner be blue or green?");
    await page.getByRole("textbox").first().fill("Green, please");
    await page.getByRole("button", { name: /Send|Answer|Reply/ }).click();
    await expect(page.getByRole("main")).toContainText("The banner is green.");
  });

  test("work that was handed over comes back", async ({ page, api }) => {
    await api.agent("Rosa");
    const lead = await api.agent("Till", { can_delegate: true });
    const task = await api.task(lead, "Ask Rosa for the numbers of May");
    await page.goto(`/tasks/${task.id}`);
    await expect(page.getByRole("main")).toContainText("The numbers for May are 12 and 30.");
    await expect(page.getByRole("link", { name: /Tell me the numbers/ }).first()).toBeVisible();
  });
});

test("a teammate is created from a role and can be changed", async ({ page }) => {
  await page.goto("/teammates");
  await page.getByRole("link", { name: "Add teammate" }).first().click();
  await page.getByRole("link", { name: /Research assistant/i }).click();
  await page.getByLabel("Name", { exact: true }).fill("Uma");
  await page.getByRole("button", { name: "Add Uma" }).click();
  await expect(page.getByRole("heading", { name: "Uma", level: 1 })).toBeVisible();
  await page.getByRole("link", { name: "Profile" }).click();
  await page.getByLabel("Role").fill("Librarian");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Saved").first()).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Role")).toHaveValue("Librarian");
});

test("an automation starts work when its address is called", async ({ page, api, request }) => {
  await api.agent("Vera");
  await page.goto("/automations/new?when=webhook");
  await page.getByLabel("Task", { exact: true }).fill("Write the launch notes");
  await page.getByLabel("Teammate").selectOption({ label: "Vera" });
  await page.getByLabel("Name of this automation").fill("Deploy finished");
  await page.getByRole("button", { name: "Add automation" }).click();
  await expect(page.getByText("For safety it is not shown again")).toBeVisible();
  const address = await page.getByRole("group", { name: "Address" }).locator("code").innerText();
  const secret = await page.getByRole("group", { name: "Secret" }).locator("code").innerText();

  expect((await request.post(address, { data: {} })).status()).toBe(401);
  const headers = { "x-openteammate-token": secret, "x-request-id": "deploy-1" };
  const first = await request.post(address, { data: { version: 2 }, headers });
  expect(first.ok(), await first.text()).toBe(true);
  await expect(page.getByRole("link", { name: "Webhook received" }).first()).toBeVisible();

  await page.getByRole("button", { name: "Switch off" }).click();
  await expect(page.getByRole("button", { name: "Switch on" })).toBeVisible();
  const [row] = (await api.send<AutomationOut[]>("GET", "/automations")).filter(
    (a) => a.name === "Deploy finished",
  );
  expect(row?.enabled).toBe(false);
});

test("a custom tool can be described and tried", async ({ page }) => {
  await page.goto("/integrations/tools/new");
  await page.getByLabel("Name", { exact: true }).fill("Look up an order");
  await page.getByLabel(/What does it do/).fill("Shows one order of the shop");
  await page.getByLabel("Address").fill(`${MODEL}/orders/{order}`);
  await page.getByRole("button", { name: "Add tool" }).click();
  await expect(page.getByRole("heading", { name: "Try it" })).toBeVisible();
  await page.getByLabel("Order", { exact: true }).fill("C99");
  await page.getByRole("button", { name: "Send a GET request" }).click();
  await expect(page.getByText("It works")).toBeVisible();
  expect(await received("C99")).toMatchObject([{ method: "GET", url: "/orders/C99" }]);
});

test("the tools of an MCP server reach a teammate", async ({ page, api }) => {
  const walt = await api.agent("Walt");
  const backend = resolve(import.meta.dirname, "../../backend");
  await page.goto("/mcp");
  await page.getByRole("button", { name: "Add server" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill("Notes");
  await dialog.getByLabel("Command").fill(`${backend}/.venv/bin/python`);
  await dialog.getByLabel("Arguments").fill(`${backend}/tests/mcp_fixture.py`);
  await dialog.getByRole("button", { name: "Add and test" }).click();
  await expect(page.getByRole("heading", { name: "Add note" })).toBeVisible({ timeout: 15_000 });

  await page.getByRole("button", { name: "Give tools to a teammate" }).click();
  await dialog.getByLabel("Teammate").selectOption({ label: "Walt" });
  await dialog.getByLabel(/^Add note/).check();
  await dialog.getByRole("button", { name: "Save for Walt" }).click();
  await expect(dialog).toHaveCount(0);

  const task = await api.task(walt, "Write a note about the meeting");
  await page.goto(`/tasks/${task.id}`);
  await page
    .getByRole("article")
    .filter({ hasText: "Walt wants to" })
    .getByRole("button", { name: "Approve", exact: true })
    .click();
  await expect(page.getByRole("main")).toContainText("The note is saved.");
});

test("a model is tested and another one downloaded", async ({ page }) => {
  await page.goto("/settings/models");
  await page.getByRole("button", { name: "Test this model" }).click();
  await expect(page.getByText("It can use tools, so it can work on tasks.")).toBeVisible();
  await page.getByText("Download a model").click();
  await page.getByLabel("Name of the model").fill("tiny:1b");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByText(/Downloaded/).first()).toBeVisible();
});

test("memory is saved and survives a reload", async ({ page }) => {
  await page.goto("/settings/memory");
  const field = page.getByLabel("About you");
  await field.fill("# About you\n\n- Prefers short answers\n");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved").first()).toBeVisible();
  await page.reload();
  await expect(field).toHaveValue(/Prefers short answers/);
});
