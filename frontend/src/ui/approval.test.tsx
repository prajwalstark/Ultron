import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ApprovalOut } from "../api/types";
import { serve, show } from "../test/render";
import { ApprovalCard } from "./approval";

const approval: ApprovalOut = {
  id: "a1",
  task_id: "t1",
  task_title: "Announce the release",
  agent_id: null,
  tool: "send_message",
  tool_name: "gmail_send_message",
  source: "integration",
  summary: "Send an email to ana@example.com",
  arguments: { to: ["ana@example.com"], subject: "Hello", body: "Version 2 is out." },
  parameters: {
    type: "object",
    properties: {
      to: { type: "array", items: { type: "string" } },
      subject: { type: "string" },
      body: { type: "string" },
    },
    required: ["to", "subject", "body"],
  },
  risk: "send",
  reason: "This reaches people or systems outside OpenTeammate.",
  status: "pending",
  note: "",
  created_at: new Date().toISOString(),
  decided_at: null,
} as unknown as ApprovalOut;

const bodyOf = (mock: ReturnType<typeof serve>, path: string) => {
  const sent = mock.mock.calls.find(([url]) => String(url).endsWith(path));
  return sent ? JSON.parse(String(sent[1]?.body)) : undefined;
};

describe("ApprovalCard", () => {
  it("shows every argument exactly as it will be used", () => {
    serve({ "GET /api/agents": { body: [] } });
    show(<ApprovalCard approval={approval} />);
    expect(screen.getByRole("heading")).toHaveTextContent(
      "A teammate wants to send an email to ana@example.com",
    );
    for (const text of ["ana@example.com", "Hello", "Version 2 is out."])
      expect(screen.getByText(text)).toBeVisible();
  });

  it("approves without changes in one step", async () => {
    const fetch = serve({
      "GET /api/agents": { body: [] },
      "POST /api/approvals/a1/approve": { body: { ...approval, status: "approved" } },
    });
    show(<ApprovalCard approval={approval} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(bodyOf(fetch, "/a1/approve")).toEqual({}));
  });

  it("sends the changed arguments", async () => {
    const fetch = serve({
      "GET /api/agents": { body: [] },
      "POST /api/approvals/a1/approve": { body: { ...approval, status: "approved" } },
    });
    show(<ApprovalCard approval={approval} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit first" }));
    await userEvent.type(screen.getByLabelText("Subject"), " Ana");
    await userEvent.click(screen.getByRole("button", { name: "Approve with changes" }));
    await waitFor(() =>
      expect(bodyOf(fetch, "/a1/approve")).toEqual({
        arguments: { ...approval.arguments, subject: "Hello Ana" },
      }),
    );
  });

  it("keeps the changes when the server refuses them", async () => {
    serve({
      "GET /api/agents": { body: [] },
      "POST /api/approvals/a1/approve": {
        status: 422,
        body: {
          title: "Unprocessable",
          status: 422,
          detail: "Invalid arguments. to: not an address",
        },
      },
    });
    show(<ApprovalCard approval={approval} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit first" }));
    await userEvent.type(screen.getByLabelText("Subject"), " Ana");
    await userEvent.click(screen.getByRole("button", { name: "Approve with changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not an address");
    expect(screen.getByLabelText("Subject")).toHaveValue("Hello Ana");
  });

  it("asks for the reason before it rejects", async () => {
    const fetch = serve({
      "GET /api/agents": { body: [] },
      "POST /api/approvals/a1/reject": { body: { ...approval, status: "rejected" } },
    });
    show(<ApprovalCard approval={approval} />);
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(bodyOf(fetch, "/a1/reject")).toBeUndefined();
    await userEvent.type(screen.getByLabelText(/instead/), "Ask Ana first");
    await userEvent.click(screen.getByRole("button", { name: "Reject action" }));
    await waitFor(() => expect(bodyOf(fetch, "/a1/reject")).toEqual({ note: "Ask Ana first" }));
  });
});
