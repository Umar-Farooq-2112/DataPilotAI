import { expect, test } from "@playwright/test";

test("home page shows the API status", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("h1")).toContainText("API:");
});
