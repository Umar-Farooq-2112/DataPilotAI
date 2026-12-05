import { expect, test } from "@playwright/test";

test("an unauthenticated visit to a protected page redirects to /login with next=", async ({
  page,
}) => {
  await page.goto("/connections");
  await expect(page).toHaveURL(/\/login\?next=%2Fconnections/);
});

test("an unauthenticated visit to the full-page canvas route also redirects to /login (SPEC-016 R12)", async ({
  page,
}) => {
  await page.goto("/agents/agt_1/canvas");
  await expect(page).toHaveURL(/\/login\?next=%2Fagents%2Fagt_1%2Fcanvas/);
});

test("the root page redirects to /login when signed out", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
});

test("the login page itself is reachable directly", async ({ page }) => {
  await page.goto("/login");
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});
