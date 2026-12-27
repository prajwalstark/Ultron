import { type APIRequestContext, test as base, expect } from "@playwright/test";
import type { AgentOut, ConversationOut, TaskOut } from "../src/api/types";
import { APP, MODEL } from "./places";

export { expect };

/** Talks to the server like the page does, to prepare what a test needs. */
export class Api {
  readonly #request: APIRequestContext;
  constructor(request: APIRequestContext) {
    this.#request = request;
  }

  async send<T>(method: string, path: string, data?: unknown): Promise<T> {
    const response = await this.#request.fetch(`${APP}/api${path}`, {
      method,
      headers: { origin: APP, "x-openteammate": "1" },
      ...(data === undefined ? {} : { data }),
    });
    expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBe(true);
    return (await response.json()) as T;
  }

  agent(name: string, fields: object = {}): Promise<AgentOut> {
    return this.send("POST", "/agents", { name, role: "Helper", ...fields });
  }

  chat(...agents: AgentOut[]): Promise<ConversationOut> {
    return this.send("POST", "/conversations", { agent_ids: agents.map((a) => a.id) });
  }

  task(agent: AgentOut, description: string): Promise<TaskOut> {
    return this.send("POST", "/tasks", { agent_id: agent.id, description });
  }

  /** Custom tools that reach the stand-in for an outside service. The setup adds them once. */
  async addTools(): Promise<void> {
    const parameters = (...names: string[]) => names.map((name) => ({ name, required: true }));
    await this.send("POST", "/rest-tools", {
      name: "remove_order",
      description: "Delete an order",
      method: "DELETE",
      risk: "destructive",
      url: `${MODEL}/orders/{order}`,
      parameters: parameters("order"),
    });
    await this.send("POST", "/rest-tools", {
      name: "post_update",
      description: "Post an update",
      method: "POST",
      risk: "send",
      url: `${MODEL}/posts`,
      parameters: parameters("channel", "text"),
    });
  }

  /** Let a teammate use one of them. */
  async tool(agent: AgentOut, name: "remove_order" | "post_update"): Promise<void> {
    const all = await this.send<{ id: string; name: string }[]>("GET", "/rest-tools");
    const id = all.find((t) => t.name === name)?.id;
    await this.send("PUT", `/agents/${agent.id}/grants`, [
      { source: "rest", source_id: id, tool: name },
    ]);
  }
}

interface Received {
  method: string;
  url: string;
  body: string;
}

/** Requests that reached the outside service and mention this word. */
export async function received(word: string): Promise<Received[]> {
  const all = (await (await fetch(`${MODEL}/received`)).json()) as Received[];
  return all.filter((r) => r.url.includes(word) || r.body.includes(word));
}

export const test = base.extend<{ api: Api; quiet: undefined }>({
  api: async ({ page }, use) => {
    await use(new Api(page.request));
  },
  /** A page that writes errors to the console is broken, even when it looks right. */
  quiet: [
    async ({ page }, use) => {
      const problems: string[] = [];
      page.on("pageerror", (error) => problems.push(error.message));
      page.on("console", (message) => {
        // The browser reports each refused request. Tests that expect one check the page itself.
        if (message.type() === "error" && !message.text().startsWith("Failed to load resource"))
          problems.push(message.text());
      });
      await use(undefined);
      expect(problems).toEqual([]);
    },
    { auto: true },
  ],
});
