import {navigate} from "./navigation";
import { expect, test } from "@playwright/test";

test("build a team, run specialist subgraphs, compare, inspect, and cancel an optional schedule", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Team Tester");
  await page
    .getByLabel("Email address")
    .fill(`team-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await navigate(page, "Collaboration");
  await expect(
    page.getByRole("heading", { name: "Build an agent team", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Add local reviewer", exact: true })
    .click();
  await page
    .getByRole("checkbox", { name: "Evidence reviewer", exact: true })
    .check();
  await page
    .getByLabel("Responsibility for Evidence reviewer")
    .fill("Review the evidence and flag gaps");
  await page.getByRole("button", { name: "Save team", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Team saved");
  await page
    .getByRole("button", { name: "Start team run", exact: true })
    .click();
  await expect(page.locator(".message.assistant")).toContainText(
    "Team response",
  );
  await expect(page.locator(".message.assistant")).toContainText(
    "Evidence reviewer",
  );
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await navigate(page, "Collaboration");
  await page.getByLabel("Team task").fill("Review Atlas evidence");
  await page
    .getByLabel("Required terms for comparison")
    .fill("Atlas, missingphrase");
  await page
    .getByRole("button", { name: "Compare with single agent", exact: true })
    .click();
  const pair = page.locator(".evaluation-pair").first();
  await expect(pair.locator(".evaluation-result").first()).toContainText(
    "completed",
    { timeout: 20000 },
  );
  await expect(pair.locator(".evaluation-result").last()).toContainText(
    "completed",
    { timeout: 20000 },
  );
  await expect(pair).toContainText("Keyword coverage: 50%");
  await pair
    .getByRole("button", { name: "Inspect activity", exact: true })
    .last()
    .click();
  await expect(
    page.getByRole("heading", {
      name: "Team activity: completed",
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.locator(".collaboration-page")).toContainText(
    "Evidence reviewer completed",
  );
  await page
    .getByLabel("Run once at (your local time)")
    .fill(
      new Date(Date.now() + 3600000)
        .toLocaleString("sv-SE")
        .replace(" ", "T")
        .slice(0, 16),
    );
  await page
    .getByRole("button", { name: "Schedule one run", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Cancel schedule", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Cancel schedule", exact: true })
    .click();
  await expect(page.getByRole("status")).toContainText("Schedule cancelled");
  await page.screenshot({
    path: "/tmp/agent360-stage5-collaboration.png",
    fullPage: true,
  });
  await page.reload();
  await navigate(page, "Collaboration");
  await expect(page.locator(".evaluation-pair")).toContainText(
    "Keyword coverage: 50%",
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    .toBeTruthy();
  await page.screenshot({
    path: "/tmp/agent360-stage5-mobile.png",
    fullPage: true,
  });
  expect(errors).toEqual([]);
});
