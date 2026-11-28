import {navigate} from "./navigation";
import { expect, test, type Page } from "@playwright/test";

async function register(page: Page, prefix: string) {
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up", exact: true }).click();
  await page.getByLabel("Your name").fill("Tool Tester");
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

async function prepareNote(page: Page) {
  const agents = await (await page.request.get("/api/v1/agents")).json();
  const agent = agents[0];
  const policy = await (await page.request.get(`/api/v1/agents/${agent.id}/policy`)).json();
  delete policy.version;
  await page.request.put(`/api/v1/agents/${agent.id}/policy`, {data:{...policy,enabled_tools:["create_note"]}});
  const conversation = await (await page.request.post("/api/v1/conversations", {data:{agent_id:agent.id}})).json();
  const run = await (await page.request.post("/api/v1/runs", {data:{conversation_id:conversation.id,message:"Save the milestone note",tool_request:{name:"create_note",arguments:{title:"Approved milestone",body:"Ready for review"}}}})).json();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/runs/${run.id}`)).json()).status).toBe("waiting_for_approval");
  await page.reload();
  await page.locator(".conversation-list .conversation-link").filter({hasText:"Save the milestone note"}).first().click();
  return run.id;
}

test("chat keeps approvals and history while the manual tools page is removed", async ({page}) => {
  await register(page,"tools");
  await page.locator(".workspace-settings summary").click();
  await expect(page.getByRole("button",{name:"Tools and controls",exact:true})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"Tools",exact:true})).toHaveCount(0);
  await expect(page.locator(".workspace-settings").getByRole("button",{name:"Knowledge",exact:true})).toBeVisible();
  await page.locator(".workspace-settings summary").click();
  await prepareNote(page);
  const approval = page.getByRole("region",{name:"Tool approval"});
  await expect(approval).toContainText("Approved milestone");
  await page.reload();
  await expect(approval).toContainText("Approved milestone");
  await approval.getByRole("button",{name:"Approve action"}).click();
  await expect(page.locator(".message.assistant")).toContainText("Local note saved: Approved milestone");
  await navigate(page,"Run history");
  await page.getByRole("button",{name:"Inspect",exact:true}).first().click();
  await expect(page.getByRole("dialog")).toContainText("create_note · completed");
});

test("rejecting a tool action in chat performs no write", async ({page}) => {
  await register(page,"reject");
  await prepareNote(page);
  await page.getByRole("button",{name:"Reject action"}).click();
  await expect(page.locator(".message.assistant")).toContainText("No action was performed");
  expect(await (await page.request.get("/api/v1/notes")).json()).toEqual([]);
});

test("stop a streaming response and view execution controls on mobile", async ({
  page,
}) => {
  await register(page, "cancel");
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("Please keep this example going. ".repeat(80));
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant")).toContainText(
    "local mock mode",
  );
  await page.getByRole("button", { name: "Stop run", exact: true }).click();
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBe(true);
  await page.screenshot({
    path: "/tmp/agent360-stage3-mobile.png",
    fullPage: true,
  });
});

test("a historical error event does not close an active recovered stream", async ({
  page,
}) => {
  await register(page, "replay");
  let first = true;
  await page.route("**/api/v1/runs/*/events", async (route) => {
    if (first) {
      first = false;
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: 'id: 0\nevent: error\ndata: {"status":"failed","message":"Earlier attempt failed"}\n\n',
      });
    } else await route.continue();
  });
  await page
    .getByRole("textbox", { name: "Message your agent" })
    .fill("Test stream recovery with a longer response. ".repeat(100));
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".message.assistant")).toContainText(
    "Reconnecting",
  );
  await expect(
    page.getByRole("button", { name: "Stop run", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Stop run", exact: true }).click();
  await expect(page.locator(".chat-agent")).toContainText(
    "Ready when you are",
    { timeout: 15_000 },
  );
});

test("failed responses remain visible beside the question after reload", async ({page}) => {
  await register(page,"failed-status");
  const agent = (await (await page.request.get("/api/v1/agents")).json())[0];
  const policy = await (await page.request.get(`/api/v1/agents/${agent.id}/policy`)).json();
  delete policy.version;
  await page.request.put(`/api/v1/agents/${agent.id}/policy`,{data:{...policy,max_steps:1}});
  const conversation = await (await page.request.post("/api/v1/conversations",{data:{agent_id:agent.id}})).json();
  const run = await (await page.request.post("/api/v1/runs",{data:{conversation_id:conversation.id,message:"Explain Nepal"}})).json();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/runs/${run.id}`)).json()).status).toBe("failed");
  await page.reload();
  await page.locator(".conversation-link").filter({hasText:"Explain Nepal"}).click();
  await expect(page.locator(".message.user").getByRole("alert")).toContainText("Response failed: Execution step budget exceeded");
  await page.reload();
  await expect(page.locator(".message.user").getByRole("alert")).toContainText("Response failed:");
});

test("durable status polling completes a response when the stream emits nothing", async ({page}) => {
  await page.addInitScript(() => {
    // Simulate a connection that stays open but loses every SSE event.
    class SilentStream extends EventTarget {
      onerror = null;
      readyState = 1;
      close() {this.readyState = 2;}
    }
    Object.defineProperty(window,"EventSource",{value:SilentStream,configurable:true});
  });
  await register(page,"silent-stream");
  await page.getByLabel("Message your agent").fill("Please explain Nepal in a short paragraph.");
  await page.getByRole("button",{name:"Send message",exact:true}).click();
  await expect(page.locator(".message.assistant")).toContainText("local mock mode",{timeout:15000});
  await expect(page.locator(".chat-agent")).toContainText("Ready when you are");
  await expect(page.locator(".typing-cursor")).toHaveCount(0);
});
