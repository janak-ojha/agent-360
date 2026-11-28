import {navigate} from "./navigation";
import { expect, test, type Page } from "@playwright/test";

async function register(page: Page, prefix: string) {
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Stage Four Tester");
  await page
    .getByLabel("Email address")
    .fill(`${prefix}-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await expect(
    page.locator(".chat-panel"),
  ).toBeVisible();
}

test("memory saves and updates automatically in chat, and persists without manual memory commands", async ({page}) => {
  await register(page,"memory");
  const send = async (text:string) => {
    await page.getByLabel("Message your agent").fill(text);
    await page.getByRole("button",{name:"Send message",exact:true}).click();
    await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
    await expect(page.locator(".message.assistant").last()).toBeVisible();
  };
  await send("My project uses FastAPI and React");
  await page.getByRole("button",{name:"New chat",exact:true}).click();
  await send("What is my project stack?");
  await expect(page.locator(".message.assistant").last()).toContainText("My project uses FastAPI and React.");
  await send("My project uses FastAPI, React, and PostgreSQL");
  await page.reload();
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await send("What is my project stack?");
  await expect(page.locator(".message.assistant").last()).toContainText("PostgreSQL");
  await page.screenshot({path:"/tmp/agent360-automatic-memory.png",fullPage:true});
});

test("MCP discovery, permission, approval, usage report, and mobile layout", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await register(page, "mcp");
  await navigate(page, "MCP connections");
  await page.getByText('Advanced: custom MCP servers and local demo',{exact:true}).click();
  await page
    .getByRole("button", { name: "Add connection", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Discover tools", exact: true })
    .click();
  await page.getByRole("checkbox", { name: /echo Echo text/ }).check();
  await page
    .getByLabel("Discovered tool")
    .selectOption({ label: "Local MCP demo / echo" });
  await page
    .getByRole("button", { name: "Grant agent permission", exact: true })
    .click();
  await expect(page.getByRole("status")).toContainText("permission granted");
  await page
    .getByLabel("Tool arguments (JSON)")
    .fill('{"text":"Stage four protocol approval"}');
  await page.screenshot({
    path: "/tmp/agent360-stage4-mcp.png",
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Request MCP call", exact: true })
    .click();
  const approval = page.getByRole("region", { name: "Tool approval" });
  await expect(approval).toContainText("Stage four protocol approval");
  await page
    .getByRole("button", { name: "Approve action", exact: true })
    .click();
  await expect(page.locator(".message.assistant")).toContainText(
    "MCP tool result",
  );
  await expect(page.locator(".message.assistant")).toContainText(
    "Stage four protocol approval",
  );
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await navigate(page, "Usage");
  await expect(
    page.getByRole("heading", { name: "Workspace usage", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".usage-cards")).toContainText("Total runs1");
  await expect(page.locator(".stage4-table")).toContainText(
    "Everyday assistant",
  );
  await page.getByLabel("Reporting period").selectOption("7");
  await expect(page.locator(".usage-cards")).toContainText("Tool calls1");
  await page.screenshot({
    path: "/tmp/agent360-stage4-usage.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Open navigation" }).click();
  await navigate(page, "MCP connections");
  await page.getByText('Advanced: custom MCP servers and local demo',{exact:true}).click();
  await expect(
    page.getByRole("heading", {
      name: "Approved MCP connections",
      exact: true,
    }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    .toBeTruthy();
  await page.screenshot({
    path: "/tmp/agent360-stage4-mobile.png",
    fullPage: true,
  });
  await page
    .getByRole("button", { name: "Disable connection", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Enable connection", exact: true }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "Open navigation" }).click();
  await expect(page.getByRole("button",{name:"Tools and controls",exact:true})).toHaveCount(0);
  expect(errors).toEqual([]);
});
