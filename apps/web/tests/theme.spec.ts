import { expect, test } from "@playwright/test";

test("the theme toggle switches and persists across reloads", async ({
  page,
}) => {
  await page.goto("/login");
  const toggle = page.getByRole("button", { name: /Theme:/ });
  await expect(toggle).toBeVisible();

  await toggle.click(); // system -> light
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});
