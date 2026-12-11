import { expect, test } from "@playwright/test";

test("simulation dashboard displays actual fixture data and supports keyboard navigation", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("SIMULATION", { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: /Detection counts/ })).toBeVisible();
  await expect(page.getByText("Storage full")).toBeVisible();
  if (process.env.DASHBOARD_SCREENSHOTS) {
    await page.screenshot({ path: "../artifacts/phase-6-overview.png", fullPage: true });
  }
  await page.getByRole("link", { name: "Detections", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Detection history" })).toBeVisible();
  await expect(page.getByText("1–8 of 12")).toBeVisible();
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(page.getByText("9–12 of 12")).toBeVisible();
  await page.getByRole("textbox", { name: "Search detections" }).fill("roof");
  await expect(page.getByText("1–4 of 4")).toBeVisible();
  expect(errors).toEqual([]);
});

test("recordings verify, preview and show delivery filters", async ({ page }) => {
  await page.goto("/recordings/");
  await page.getByRole("button", { name: "Verify", exact: true }).first().click();
  await expect(page.getByText("Verified", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Preview", exact: true }).first().click();
  const preview = page.getByRole("dialog", { name: "Recording preview" });
  await expect(preview).toBeVisible();
  await expect(preview.getByText(/14 verified frames/)).toBeVisible();
  await preview.getByRole("button", { name: "Play preview" }).click();
  await expect(preview.getByRole("button", { name: "Pause" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(preview).not.toBeVisible();
  await page.getByRole("link", { name: "Notifications" }).click();
  await page.getByRole("combobox", { name: "Notification state" }).selectOption("pending");
  await expect(page.getByText("1–3 of 3")).toBeVisible();
});

test("small screens and browser-only controls", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/settings/");
  await expect(page.getByRole("heading", { name: "Runtime configuration" })).toBeVisible();
  await page.getByRole("checkbox", { name: "Live updates" }).uncheck();
  await expect(page.getByRole("button", { name: "Toggle live updates" })).toHaveText("Live paused");
  await page.reload();
  await expect(page.getByRole("checkbox", { name: "Live updates" })).not.toBeChecked();
  await page.getByRole("link", { name: "Devices" }).click();
  await expect(page.getByRole("heading", { name: "Adapter inventory" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Devices" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});
