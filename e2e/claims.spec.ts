import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

test("the queue lists every claim, all waiting", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(25);
  await expect(page.locator(".count.state-waiting .big")).toHaveText("25");
});

test("a claim opens with its story and documents", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "CLM-1001" }).first().click();
  await expect(page.getByText("Meridian Air").first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run agent" })).toBeVisible();
});

test("the instructions page is read only", async ({ page }) => {
  await page.goto("/#/instructions");
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.locator("textarea, input")).toHaveCount(0);
});

test("a capped run fills in the to-do list and leaves the rest waiting", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("Claims to work").fill("2");
  await page.getByRole("button", { name: "Run queue" }).click();
  await expect(page.getByText("Worked 2 claims.")).toBeVisible();
  const todos = page.locator(".todos li");
  await expect(todos).toHaveCount(2);
  await expect(todos.locator(".todo-done")).toHaveCount(2);
  await expect(page.locator(".count.state-waiting .big")).toHaveText("23");
  await expect(page.locator(".count.state-awaiting_sign_off .big")).toHaveText(
    "1",
  );
});

test("a payout over $1,000 waits for sign-off, then is paid", async ({
  page,
}) => {
  await page.goto("/#/claims/CLM-1002");
  await expect(page.locator("h1 .chip")).toHaveText("Waiting for sign-off");
  await expect(
    page.getByText("Read claims manual section 9").first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Sign off" }).click();
  // Only the agent's service can pay it, so the payment shows the sign-off arrived.
  await expect(page.locator("h1 .chip")).toHaveText("Decided");
  await expect(
    page.getByText("Paid $1,150.00 after sign-off by Dana Whitfield"),
  ).toBeVisible();
});

test("the agent can be run on one claim", async ({ page }) => {
  await page.goto("/#/claims/CLM-1004");
  await page.getByRole("button", { name: "Run agent" }).click();
  await expect(page.locator("h1 .chip")).toHaveText("Decided");
  await expect(
    page.getByRole("heading", { name: "Sections read" }),
  ).toBeVisible();
  await expect(
    page.getByText("Read policy wording section 3").first(),
  ).toBeVisible();
});
