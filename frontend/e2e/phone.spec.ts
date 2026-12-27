import { expect, received, test } from "./app";

test("a phone is enough to chat, approve and stop work", async ({ page, api }) => {
  const yara = await api.agent("Yara");
  await api.tool(yara, "post_update");
  await api.task(yara, "Announce the release Heron in the news channel");
  await page.goto("/");
  const bar = page.getByRole("navigation", { name: "Main" });
  await bar.getByRole("link", { name: /Needs you/ }).click();
  const card = page.getByRole("article").filter({ hasText: "Version Heron is out." });
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.poll(() => received("Heron")).toHaveLength(1);

  await page.goto(`/chat?with=${yara.id}`);
  await page.getByRole("textbox", { name: "Message to Yara" }).fill("Take your time");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  await expect(page.getByRole("log")).toContainText("You stopped this reply.");
});

test("everything that is pressed is large enough for a finger", async ({ page, api }) => {
  const zoe = await api.agent("Zoe");
  await api.tool(zoe, "remove_order");
  for (const path of ["/", "/approvals", "/tasks", "/chat", `/teammates/${zoe.id}`]) {
    await page.goto(path);
    await expect(page.getByRole("heading").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    const small = await page
      .locator(":not(p) > :is(button, select, input):visible, nav a:visible")
      .evaluateAll((elements) =>
        elements
          .map((element) => {
            // A checkbox is pressed through its label.
            const target = element.closest("label") ?? element;
            const { width, height } = target.getBoundingClientRect();
            return { name: element.outerHTML.slice(0, 120), width, height };
          })
          .filter(({ width, height }) => width > 1 && (height < 43.5 || width < 24)),
      );
    expect(small, path).toEqual([]);
  }
});

test("the app can be installed", async ({ page, request }) => {
  await page.goto("/");
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  for (const { src, type } of manifest.icons) {
    const icon = await request.get(src);
    expect(icon.headers()["content-type"], src).toContain(type);
  }
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveCount(1);
});
