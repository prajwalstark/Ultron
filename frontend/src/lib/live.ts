import { create } from "zustand";
import { queryClient, refreshReads } from "../api/queries";
import type { Endpoints } from "../api/types";

type Reads = Extract<keyof Endpoints, `GET ${string}`>;

/** Text that is being written right now, by message. */
interface Draft {
  text: string;
  thinking: string;
  /** Characters missing in the middle: the page joined late or lost its connection. */
  broken: boolean;
}

interface LiveState {
  connected: boolean;
  drafts: Record<string, Draft>;
}

export const useLive = create<LiveState>(() => ({ connected: true, drafts: {} }));

export interface LiveEvent {
  type: string;
  [field: string]: unknown;
}

const TASKS: Reads[] = [
  "GET /tasks",
  "GET /tasks/{task_id}",
  "GET /tasks/{task_id}/timeline",
  "GET /overview",
  "GET /counts",
  "GET /agents",
];
/** Which reads an event makes out of date. */
const AFFECTS: Record<string, Reads[]> = {
  task: TASKS,
  tool: ["GET /tasks/{task_id}", "GET /tasks/{task_id}/timeline"],
  event: ["GET /activity", "GET /tasks/{task_id}/timeline", "GET /overview"],
  approval: ["GET /approvals", ...TASKS],
  message: ["GET /conversations"],
  conversation: ["GET /conversations", "GET /conversations/{conversation_id}"],
  automation: ["GET /automations", "GET /automations/{automation_id}/runs", "GET /overview"],
  agent: ["GET /agents", "GET /agents/{agent_id}", "GET /overview", "GET /tools"],
  integration: ["GET /integrations", "GET /overview", "GET /tools", "GET /rest-tools"],
  notification: ["GET /notifications", "GET /counts"],
  notification_read: ["GET /notifications", "GET /counts"],
  memory: ["GET /memory", "GET /memory/{file}/{owner_id}"],
  model_pull: ["GET /providers/{provider_id}/pulls"],
};

const pending = new Set<Reads>();
const conversations = new Set<string>();
let timer: ReturnType<typeof setTimeout> | undefined;

/** Bursts of events cause one refresh. */
function refreshSoon(): void {
  if (timer) return;
  timer = setTimeout(() => {
    timer = undefined;
    const reads = [...pending];
    const talks = [...conversations];
    pending.clear();
    conversations.clear();
    void refreshReads(queryClient, reads);
    for (const id of talks)
      void queryClient.invalidateQueries({ queryKey: ["GET messages", id], exact: false });
  }, 120);
}

function addDelta(event: LiveEvent): void {
  const id = String(event["message_id"] ?? "");
  const chunk = String(event["text"] ?? "");
  if (!id) return;
  useLive.setState(({ drafts }) => {
    const draft = drafts[id] ?? { text: "", thinking: "", broken: false };
    if (event["kind"] !== "text")
      return { drafts: { ...drafts, [id]: { ...draft, thinking: draft.thinking + chunk } } };
    const offset = Number(event["offset"] ?? 0);
    const next =
      offset <= draft.text.length
        ? {
            ...draft,
            text: draft.text.slice(0, offset) + chunk,
            broken: offset > 0 && draft.broken,
          }
        : { ...draft, broken: true };
    return { drafts: { ...drafts, [id]: next } };
  });
}

export function dropDraft(messageId: string): void {
  useLive.setState(({ drafts }) => {
    if (!(messageId in drafts)) return { drafts };
    const { [messageId]: _, ...rest } = drafts;
    return { drafts: rest };
  });
}

/** Apply one event from the server. */
export function handleEvent(event: LiveEvent): void {
  if (event.type === "delta") {
    addDelta(event);
    return;
  }
  if (event.type === "resync") {
    // Events were missed. Everything on screen is loaded again.
    useLive.setState({ drafts: {} });
    void queryClient.invalidateQueries();
    return;
  }
  for (const read of AFFECTS[event.type] ?? []) pending.add(read);
  if (typeof event["conversation_id"] === "string") conversations.add(event["conversation_id"]);
  if (event.type === "notification") void showNotification(event);
  if (event.type === "model_pull" && event["done"])
    pending.add("GET /providers/{provider_id}/models");
  refreshSoon();
}

async function showNotification(event: LiveEvent): Promise<void> {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  if (document.visibilityState === "visible") return;
  const registration = await navigator.serviceWorker?.getRegistration();
  const link = String(event["link"] ?? "/");
  const options = { body: String(event["body"] ?? ""), icon: "/icon-192.png", data: { link } };
  const title = String(event["title"] ?? "OpenTeammate");
  // Phones only allow notifications through the service worker.
  if (registration) await registration.showNotification(title, options);
  else new Notification(title, options);
}

/** Keep a connection open and reconnect with growing pauses. Returns a function that ends it. */
export function connectLive(): () => void {
  let socket: WebSocket | undefined;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let attempts = 0;
  let ended = false;
  let lost = false;

  const open = () => {
    socket = new WebSocket(`${location.origin.replace(/^http/, "ws")}/api/ws`);
    socket.onmessage = (message) => {
      const event = JSON.parse(String(message.data)) as LiveEvent;
      if (event.type === "ready") {
        attempts = 0;
        useLive.setState({ connected: true });
        if (lost) handleEvent({ type: "resync" });
        lost = false;
        return;
      }
      handleEvent(event);
    };
    socket.onclose = (event) => {
      if (ended) return;
      lost = true;
      if (event.code === 4401)
        void queryClient.invalidateQueries({ queryKey: ["GET /auth/state"] });
      if (attempts >= 1) useLive.setState({ connected: false });
      const wait = Math.min(30_000, 500 * 2 ** attempts) * (0.75 + Math.random() / 2);
      attempts += 1;
      retry = setTimeout(open, wait);
    };
  };
  const hurry = () => {
    if (document.visibilityState !== "visible" || socket?.readyState !== WebSocket.CLOSED) return;
    clearTimeout(retry);
    open();
  };
  open();
  document.addEventListener("visibilitychange", hurry);
  window.addEventListener("online", hurry);
  return () => {
    ended = true;
    clearTimeout(retry);
    document.removeEventListener("visibilitychange", hurry);
    window.removeEventListener("online", hurry);
    socket?.close();
  };
}
