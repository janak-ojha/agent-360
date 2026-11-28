import {navigate} from "./navigation";
import { expect, test } from "@playwright/test";

test("create workspace, configure agent, stream chat, reload memory, inspect run, sign in again", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  const email = `alex-${Date.now()}@example.test`;
  await page.getByLabel("Your name").fill("Alex Morgan");
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await expect(
    page.locator(".chat-panel"),
  ).toBeVisible();
  await expect(page.getByRole("region", {name:"Workspace summary"})).toHaveCount(0);
  await expect(page.locator(".context-panel")).toHaveCount(0);
  await expect(page.locator(".workspace-settings")).not.toHaveAttribute("open");
  await expect(page.getByRole("button", {name:"Files",exact:true})).toBeVisible();
  await expect(page.getByRole("button", {name:"Tools",exact:true})).toBeVisible();
  await page.getByRole("button", {name:"Files",exact:true}).click();
  await expect(page.getByRole("heading", {name:"Knowledge that works for you"})).toBeVisible();
  await page.getByRole("button", {name:"New chat",exact:true}).click();
  await page.getByRole("button", {name:"Session settings",exact:true}).click();
  await expect(page.locator(".context-panel")).toBeVisible();
  await page.getByRole("button", {name:"Session settings",exact:true}).click();
  await expect(page.locator(".context-panel")).toHaveCount(0);
  await page.screenshot({
    path: "/tmp/agent360-stage1-playground.png",
    fullPage: true,
  });

  await navigate(page, /My agents/);
  await page.getByRole("button", { name: "Create agent", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Agent name").fill("Planning partner");
  await dialog
    .getByLabel("Instructions")
    .fill("Give concise explanations and remember conversation context.");
  await dialog.getByLabel("Model", {exact:true}).selectOption("mock-local");
  await dialog
    .getByRole("button", { name: "Create agent", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Planning partner", exact: true }),
  ).toBeVisible();
  const card = page
    .locator(".agent-card")
    .filter({ has: page.getByRole("heading", { name: "Planning partner" }) });
  await card.getByRole("button", { name: "Configure", exact: true }).click();
  await dialog
    .getByLabel("Instructions")
    .fill("Be brief. Keep track of the conversation.");
  await dialog.getByRole("button", { name: "Save changes" }).click();
  await expect(card.getByText("Version 2")).toBeVisible();
  await card.getByRole("button", { name: "Chat", exact: true }).click();
  await expect(page.locator(".chat-agent")).toContainText("Planning partner");

  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("My favorite color is blue.");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant")).toContainText(
    "local mock mode",
  );
  await expect(
    page.getByRole("button", { name: "Send message" }),
  ).toBeDisabled();
  await expect(page.locator(".chat-agent")).toContainText(
    "Ready when you are",
    { timeout: 15_000 },
  );
  await expect(page.locator(".message.assistant")).toHaveCount(1);
  await page.reload();
  await expect(
    page.locator(".chat-panel"),
  ).toBeVisible();
  await expect(page.locator(".message.assistant")).toContainText(
    "My favorite color is blue.",
  );
  await page
    .locator(".conversation-link")
    .filter({ hasText: "My favorite color is blue." })
    .click();
  await expect(page.locator(".message.assistant")).toContainText(
    "My favorite color is blue.",
  );
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("What did I say earlier?");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant").last()).toContainText(
    "Your first message was",
  );
  await expect(page.locator(".chat-agent")).toContainText(
    "Ready when you are",
    { timeout: 15_000 },
  );
  await page.screenshot({
    path: "/tmp/agent360-stage1-conversation.png",
    fullPage: true,
  });

  await navigate(page, "Run history");
  await expect(page.locator("tbody tr")).toHaveCount(2);
  await expect(page.locator("tbody tr").first()).toContainText("completed");
  await page
    .getByRole("button", { name: "Inspect", exact: true })
    .first()
    .click();
  await expect(page.getByRole("dialog")).toContainText(
    "Conversation context loaded",
  );
  await expect(page.getByRole("dialog")).toContainText(
    "Saving response and checkpoint",
  );
  await page.getByRole("button", { name: "Close run details" }).click();
  await page.getByRole("button", { name: /Sign out of workspace/ }).click();
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.locator(".chat-panel"),
  ).toBeVisible();
  await expect(page.locator(".conversation-link")).toHaveCount(1);
  expect(errors).toEqual([]);
});

test("mobile workspace supports navigation without horizontal overflow", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Mobile Tester");
  await page
    .getByLabel("Email address")
    .fill(`mobile-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await expect(
    page.locator(".chat-panel"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Open navigation" }).click();
  await navigate(page, /My agents/);
  await expect(
    page.getByRole("heading", { name: "A team of your own" }),
  ).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(overflow).toBe(false);
  await page.screenshot({
    path: "/tmp/agent360-stage1-mobile.png",
    fullPage: true,
  });
});

test("refresh during a streamed run restores the active conversation without duplicate messages", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Refresh Tester");
  await page
    .getByLabel("Email address")
    .fill(`refresh-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("Keep this conversation available when I refresh the browser.");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant")).toContainText(
    "local mock mode",
  );
  await page.reload();
  await expect(page.locator(".chat-agent")).toContainText(
    "Ready when you are",
    { timeout: 15_000 },
  );
  await expect(page.locator(".message.user")).toHaveCount(1);
  await expect(page.locator(".message.assistant")).toHaveCount(1);
  await expect(page.locator(".message.assistant")).toContainText(
    "Keep this conversation available",
  );
});
