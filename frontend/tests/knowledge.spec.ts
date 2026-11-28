import {navigate} from "./navigation";
import { expect, test } from "@playwright/test";

test("upload, index, attach, search, cite, preview, refresh, and delete a source", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Knowledge Tester");
  await page
    .getByLabel("Email address")
    .fill(`knowledge-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await navigate(page, "Knowledge");
  await expect(
    page.getByRole("heading", { name: "Knowledge that works for you" }),
  ).toBeVisible();
  await page.getByLabel("Upload document", { exact: true }).setInputFiles({
    name: "team-handbook.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      "Employees receive 24 vacation days per year. Vacation requests need manager approval. The support team works Monday to Friday.",
    ),
  });
  const row = page
    .locator(".document-row")
    .filter({ hasText: "team-handbook.txt" });
  await expect(row.locator(".status")).toHaveText("ready", { timeout: 15_000 });
  await page.getByRole("checkbox", { name: "team-handbook.txt" }).check();
  await page.getByRole("button", { name: "Save knowledge base" }).click();
  await expect(page.getByRole("status")).toContainText(
    "Knowledge base saved",
  );
  await page.locator(".knowledge-test summary").click();
  await page
    .getByRole("textbox", { name: "Search knowledge base" })
    .fill("vacation days");
  await page.getByRole("button", { name: "Find passages" }).click();
  await expect(page.locator(".search-results")).toContainText(
    "24 vacation days",
  );
  await page.screenshot({
    path: "/tmp/agent360-phase2-knowledge.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Chat with knowledge" }).click();
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("How many vacation days do employees receive?");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".citation-chip")).toContainText(
    "team-handbook.txt",
    { timeout: 15_000 },
  );
  await expect(page.locator(".message.assistant")).toContainText(
    "24 vacation days",
  );
  await page.locator(".citation-chip").click();
  await expect(page.getByRole("dialog")).toContainText("Page 1 · Version 1");
  await expect(page.getByRole("dialog").locator("blockquote")).toContainText(
    "24 vacation days",
  );
  await page.getByRole("button", { name: "Close source preview" }).click();
  await page.reload();
  await expect(page.locator(".citation-chip")).toContainText(
    "team-handbook.txt",
  );
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("quasar nebula telescope");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant").last()).toContainText(
    "couldn't find supporting passages",
  );
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await page.screenshot({
    path: "/tmp/agent360-phase2-citations.png",
    fullPage: true,
  });
  await navigate(page, "Knowledge");
  await page.getByRole("button", {name:"Replace team-handbook.txt",exact:true}).click();
  await page.getByLabel("Replace document",{exact:true}).setInputFiles({name:"team-handbook.txt",mimeType:"text/plain",buffer:Buffer.from("Employees receive 30 vacation days per year. Vacation requests need manager approval.")});
  await expect(row.locator(".status")).toHaveText("ready",{timeout:15000});
  await expect(row).toContainText("v2");
  await expect(page.getByRole("checkbox",{name:"team-handbook.txt",exact:true})).toBeChecked();
  await page.getByRole("button",{name:"Chat with knowledge",exact:true}).click();
  await expect(page.locator(".knowledge-toggle")).toHaveAttribute("aria-pressed","true");
  await page.getByLabel("Message your agent").fill("How many vacation days?");
  await page.getByRole("button",{name:"Send message",exact:true}).click();
  await expect(page.locator(".message.assistant").last()).toContainText("30 vacation days");
  await navigate(page, "Knowledge");
  await page
    .getByRole("button", { name: "Delete team-handbook.txt", exact: true })
    .click();
  await page
    .locator(".delete-confirm")
    .getByRole("button", { name: "Delete", exact: true })
    .click();
  await expect(page.locator(".document-row")).toHaveCount(0);
  await page.locator(".conversation-link").first().click();
  await expect(page.locator(".citation-chip")).toBeDisabled();
  await expect(page.locator(".citation-chip")).toContainText("unavailable");
  expect(errors).toEqual([]);
});

test("failed PDF indexing has an actionable error and can be retried or deleted", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("PDF Tester");
  await page.getByLabel("Email address").fill(`pdf-${Date.now()}@example.test`);
  await page.getByLabel("Password", { exact: true }).fill("test-password-123");
  await page
    .getByRole("button", { name: "Create workspace", exact: true })
    .click();
  await navigate(page, "Knowledge");
  await page.getByLabel("Upload document", { exact: true }).setInputFiles({
    name: "broken.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("not a valid pdf"),
  });
  const row = page.locator(".document-row");
  await expect(row.locator(".status")).toHaveText("failed", {
    timeout: 15_000,
  });
  await expect(row).toContainText("not a valid PDF");
  await page.getByRole("button", { name: "Retry broken.pdf" }).click();
  await expect(row.locator(".status")).toHaveText("failed");
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    )
    .toBe(true);
  await page.screenshot({
    path: "/tmp/agent360-phase2-mobile.png",
    fullPage: true,
  });
});
