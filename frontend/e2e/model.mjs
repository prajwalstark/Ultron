/**
 * A stand-in for Ollama. It speaks the same protocol over HTTP and follows a script, so the tests
 * run the real server, queue and tools without a model on the machine.
 */
import { createServer } from "node:http";

const say = (text, thinking = "") => ({ text, thinking });
const use = (name, args, text = "") => ({ text, calls: [{ function: { name, arguments: args } }] });
const plan = (...steps) =>
  use("update_plan", { steps: steps.map(([title, status]) => ({ title, status })) });
const finish = (report, outcome = "completed") => use("finish_task", { report, outcome });

/** The first script whose pattern is found in the last message from the person is used. */
const SCRIPTS = [
  [
    /delete the old order (?<order>\w+)/i,
    [
      ({ order }) => use("api_remove_order", { order }),
      ({ order }) => say(`Order ${order} is deleted.`),
    ],
    "You decided against it, so the order stays.",
  ],
  [
    /announce the release (?<name>\w+)/i,
    [
      plan(["Write the announcement", "done"], ["Post it", "in_progress"]),
      ({ name }) => use("api_post_update", { channel: "news", text: `Version ${name} is out.` }),
      plan(["Write the announcement", "done"], ["Post it", "done"]),
      finish("The announcement is posted in the news channel."),
    ],
  ],
  [
    /which colou?r/i,
    [
      use("ask_user", { question: "Should the banner be blue or green?" }),
      finish("The banner is green."),
    ],
  ],
  [
    /launch notes/i,
    [
      plan(["Collect the facts", "in_progress"], ["Write the notes", "pending"]),
      use("write_file", { path: "notes.md", content: "# Launch\n\nEverything is ready.\n" }),
      plan(["Collect the facts", "done"], ["Write the notes", "done"]),
      finish(
        "## Launch notes\n\nThe notes are in `notes.md`.\n\n- Three open questions\n- No blockers",
      ),
    ],
  ],
  [
    /write a note/i,
    [use("mcp_Notes_add_note", { text: "Remember the meeting" }), finish("The note is saved.")],
  ],
  [
    /ask (?<name>\w+) for the numbers/i,
    [
      ({ name }) =>
        use("delegate_tasks", {
          assignments: [{ teammate: name, task: "Tell me the numbers for May" }],
        }),
      finish("The numbers for May are 12 and 30."),
    ],
  ],
  [/numbers for may/i, [finish("12 and 30")]],
  [/get_time tool/i, [use("get_time", { city: "Paris" })]],
  [/take your time/i, [{ ...say("one two three ".repeat(400)), drip: 60 }]],
  [
    /dangerous html/i,
    [
      say(
        '<img src=x onerror="window.pwned=1"> <script>window.pwned=1</script> [link](javascript:window.pwned=1)',
      ),
    ],
  ],
  [
    /./,
    [
      {
        ...say(
          "Hello! Here is a short list:\n\n1. Plan the work\n2. Do it\n3. Report back\n\n```python\nprint('ready')\n```",
          "The person says hello. A short, friendly answer fits.",
        ),
        drip: 15,
      },
    ],
  ],
];

function answer({ messages }) {
  const last = messages.findLastIndex((m) => m.role === "user");
  const goal = String(messages[last]?.content ?? "");
  const since = messages.slice(last + 1);
  const [pattern, steps, refused] = SCRIPTS.find(([pattern]) => pattern.test(goal));
  if (refused && since.some((m) => m.role === "tool" && /reject/i.test(m.content)))
    return say(refused);
  const turn = since.filter((m) => m.role === "assistant").length;
  const step = steps[Math.min(turn, steps.length - 1)];
  return typeof step === "function" ? step(pattern.exec(goal).groups) : step;
}

/** What custom tools sent, so a test can check what really happened. */
const received = [];

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

createServer(async (request, response) => {
  let raw = "";
  for await (const chunk of request) raw += chunk;
  const send = (value) => {
    response.setHeader("content-type", "application/json");
    response.end(JSON.stringify(value));
  };
  if (request.url === "/api/version") return send({ version: "0.0.0-test" });
  if (request.url === "/api/tags")
    return send({
      models: [{ name: "scripted:1b", size: 1_100_000_000, capabilities: ["completion", "tools"] }],
    });
  if (request.url === "/api/show") return send({ capabilities: ["completion", "tools"] });
  if (request.url === "/api/pull") {
    for (let completed = 0; completed <= 100; completed += 20) {
      response.write(
        `${JSON.stringify({ status: "pulling", digest: "a", total: 100, completed })}\n`,
      );
      await pause(50);
    }
    return response.end(`${JSON.stringify({ status: "success" })}\n`);
  }
  if (request.url === "/received") return send(received);
  if (request.url !== "/api/chat") {
    // Everything else stands for an outside service that a custom tool talks to.
    received.push({ method: request.method, url: request.url, body: raw });
    return send({ ok: true });
  }
  const { text = "", thinking, calls, drip = 0 } = answer(JSON.parse(raw));
  const line = (message, rest = {}) => response.write(`${JSON.stringify({ message, ...rest })}\n`);
  if (thinking) line({ thinking });
  for (const piece of drip ? (text.match(/\S+\s*/g) ?? []) : [text]) {
    if (response.destroyed) return;
    line({ content: piece });
    if (drip) await pause(drip);
  }
  if (calls) line({ content: "", tool_calls: calls });
  line({}, { done: true, done_reason: "stop", prompt_eval_count: 1200, eval_count: 80 });
  response.end();
}).listen(Number(process.env.PORT ?? 11999), "127.0.0.1");
