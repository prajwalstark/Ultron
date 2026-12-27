import { afterEach, describe, expect, it, vi } from "vitest";
import { serve } from "../test/render";
import { ApiError, call, urlOf, whenSignedOut } from "./client";

afterEach(() => whenSignedOut(() => undefined));

describe("urlOf", () => {
  it("encodes path values, so they cannot reach another address", () => {
    expect(urlOf("GET /agents/{agent_id}", { path: { agent_id: "../auth/users?x=1" } })).toBe(
      "/api/agents/..%2Fauth%2Fusers%3Fx%3D1",
    );
  });
  it("leaves out empty query values", () => {
    expect(urlOf("GET /tasks", { query: { search: "a&b", agent_id: "", before: null } })).toBe(
      "/api/tasks?search=a%26b",
    );
  });
});

describe("call", () => {
  it("sends the header that the server requires from browsers", async () => {
    const fetch = serve({ "GET /api/agents": { body: [] } });
    await expect(call("GET /agents")).resolves.toEqual([]);
    expect(new Headers(fetch.mock.calls[0]?.[1]?.headers).get("x-openteammate")).toBe("1");
  });

  it("turns a refusal into a message and one text per field", async () => {
    serve({
      "POST /api/providers": {
        status: 422,
        body: {
          title: "Unprocessable",
          status: 422,
          detail: "Check the form",
          errors: { base_url: "Not valid" },
        },
      },
    });
    const failed = await call("POST /providers", {
      body: { name: "x", kind: "ollama", base_url: "x" },
    }).catch((error: unknown) => error);
    expect(failed).toBeInstanceOf(ApiError);
    expect(failed).toMatchObject({
      status: 422,
      message: "Check the form",
      fields: { base_url: "Not valid" },
    });
  });

  it("explains an answer that is not from the app", async () => {
    vi.stubGlobal("fetch", async () => new Response("<h1>Bad gateway</h1>", { status: 502 }));
    await expect(call("GET /agents")).rejects.toThrow("(502)");
  });

  it("says that the server cannot be reached", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("Failed to fetch");
    });
    await expect(call("GET /agents")).rejects.toMatchObject({ status: 0 });
  });

  it("reports an ended session, but not a wrong password", async () => {
    const signedOut = vi.fn();
    whenSignedOut(signedOut);
    const refused = { status: 401, body: { title: "Unauthorized", status: 401, detail: "No" } };
    serve({ "GET /api/agents": refused, "POST /api/auth/login": refused });
    await expect(
      call("POST /auth/login", { body: { email: "a", password: "b" } }),
    ).rejects.toThrow();
    expect(signedOut).not.toHaveBeenCalled();
    await expect(call("GET /agents")).rejects.toThrow();
    expect(signedOut).toHaveBeenCalledOnce();
  });
});
