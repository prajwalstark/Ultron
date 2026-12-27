import { expect, test } from "./app";

test("a new installation is ready after one form", async ({ page, api }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Set up your workspace" })).toBeVisible();
  await page.getByLabel("Your name").fill("Sam Rivera");
  await page.getByLabel("Email address").fill("sam@example.com");
  await page.getByLabel("Password").fill("short");
  await expect(page.getByRole("button", { name: "Create account" })).toBeDisabled();
  await page.getByLabel("Password").fill("correct horse battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("navigation", { name: "Main" }).first()).toBeVisible();

  // The model server on this machine was found without any settings.
  await page.goto("/settings/models");
  await expect(page.getByRole("heading", { name: "Ollama" })).toBeVisible();
  await api.addTools();
  await page.context().storageState({ path: "test-results/state.json" });
});
