import { expect, test } from "@playwright/test";

// SPEC-016 R13: dark/system theming and the theme toggle were removed — the app is light-only
// now. This replaces the old toggle-and-persist test with a check that the toggle is gone and the
// app never marks itself dark.
test("the app is light-only: no theme toggle, no dark data-theme", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("button", { name: /Theme:/ })).toHaveCount(0);
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", "dark");
});
