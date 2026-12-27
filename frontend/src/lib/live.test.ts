import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../api/queries";
import { connectLive, dropDraft, handleEvent, useLive } from "./live";

const delta = (text: string, offset: number, kind = "text") =>
  handleEvent({ type: "delta", message_id: "m1", kind, text, offset });
const draft = () => useLive.getState().drafts["m1"];

beforeEach(() => useLive.setState({ connected: true, drafts: {} }));

describe("streamed text", () => {
  it("is put together from its pieces", () => {
    delta("Hello ", 0);
    delta("world", 6);
    expect(draft()?.text).toBe("Hello world");
  });

  it("starts over when the teammate starts a new answer", () => {
    delta("A first try", 0);
    delta("Second", 0);
    expect(draft()?.text).toBe("Second");
  });

  it("is marked as broken when a piece is missing, instead of showing nonsense", () => {
    delta("Hello ", 0);
    delta("later", 40);
    expect(draft()).toMatchObject({ text: "Hello ", broken: true });
    delta("Again", 0);
    expect(draft()?.broken).toBe(false);
  });

  it("keeps thoughts apart from the answer", () => {
    delta("Let me see", 0, "thinking");
    delta("Yes", 0);
    expect(draft()).toMatchObject({ thinking: "Let me see", text: "Yes" });
    dropDraft("m1");
    expect(draft()).toBeUndefined();
  });
});

describe("events", () => {
  it("refresh what they change, once, however many arrive", () => {
    vi.useFakeTimers();
    queryClient.setQueryData(["GET /approvals"], []);
    queryClient.setQueryData(["GET /templates"], []);
    const refresh = vi.spyOn(queryClient, "invalidateQueries");
    const stale = (name: string) => queryClient.getQueryState([name])?.isInvalidated;
    for (let i = 0; i < 20; i++) handleEvent({ type: "approval" });
    expect(refresh).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1000);
    expect(refresh).toHaveBeenCalledOnce();
    expect(stale("GET /approvals")).toBe(true);
    expect(stale("GET /templates")).toBe(false);
  });

  it("load everything again after some were missed", () => {
    const refresh = vi.spyOn(queryClient, "invalidateQueries").mockResolvedValue();
    delta("Half an ans", 0);
    handleEvent({ type: "resync" });
    expect(useLive.getState().drafts).toEqual({});
    expect(refresh).toHaveBeenCalledWith();
  });
});

describe("connection", () => {
  const sockets: FakeSocket[] = [];
  class FakeSocket {
    static CLOSED = 3;
    readyState = 1;
    onmessage?: (event: { data: string }) => void;
    onclose?: (event: { code: number }) => void;
    readonly url: string;
    constructor(url: string) {
      this.url = url;
      sockets.push(this);
    }
    close() {
      this.readyState = 3;
    }
    drop(code = 1006) {
      this.readyState = 3;
      this.onclose?.({ code });
    }
  }
  let end = () => {};
  beforeEach(() => {
    vi.useFakeTimers();
    sockets.length = 0;
    vi.stubGlobal("WebSocket", FakeSocket);
    end = connectLive();
  });
  afterEach(() => end());

  it("comes back after a loss and then loads what was missed", () => {
    const refresh = vi.spyOn(queryClient, "invalidateQueries").mockResolvedValue();
    sockets[0]?.onmessage?.({ data: '{"type":"ready"}' });
    expect(refresh).not.toHaveBeenCalled();
    sockets[0]?.drop();
    vi.advanceTimersByTime(1000);
    expect(sockets).toHaveLength(2);
    sockets[1]?.onmessage?.({ data: '{"type":"ready"}' });
    expect(refresh).toHaveBeenCalledWith();
    expect(useLive.getState().connected).toBe(true);
  });

  it("tells the person after a second failure and waits longer each time", () => {
    sockets[0]?.drop();
    expect(useLive.getState().connected).toBe(true);
    vi.advanceTimersByTime(1000);
    sockets[1]?.drop();
    expect(useLive.getState().connected).toBe(false);
    vi.advanceTimersByTime(700);
    expect(sockets).toHaveLength(2);
    vi.advanceTimersByTime(700);
    expect(sockets).toHaveLength(3);
  });

  it("asks who is signed in when the server refuses the session", () => {
    const refresh = vi.spyOn(queryClient, "invalidateQueries").mockResolvedValue();
    sockets[0]?.drop(4401);
    expect(refresh).toHaveBeenCalledWith({ queryKey: ["GET /auth/state"] });
  });

  it("does not come back after it was ended", () => {
    end();
    sockets[0]?.drop();
    vi.runAllTimers();
    expect(sockets).toHaveLength(1);
  });
});
