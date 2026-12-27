import { CheckCircleIcon, WarningCircleIcon, XIcon } from "@phosphor-icons/react";
import { create } from "zustand";
import { cx } from "../lib/cx";
import { IconButton } from "./button";

interface Message {
  id: number;
  kind: "ok" | "bad";
  text: string;
}

const useToasts = create<{ messages: Message[] }>(() => ({ messages: [] }));
let last = 0;

function dismiss(id: number): void {
  useToasts.setState(({ messages }) => ({ messages: messages.filter((m) => m.id !== id) }));
}

function show(kind: Message["kind"], text: string): void {
  last += 1;
  const id = last;
  useToasts.setState(({ messages }) => ({
    messages: [...messages.filter((m) => m.text !== text).slice(-2), { id, kind, text }],
  }));
  // Failures stay long enough to be read twice.
  setTimeout(() => dismiss(id), kind === "bad" ? 12_000 : 4_000);
}

export const toast = {
  ok: (text: string) => show("ok", text),
  bad: (text: string) => show("bad", text),
};

export function Toasts() {
  const messages = useToasts((state) => state.messages);
  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed inset-x-3 bottom-20 z-60 grid justify-items-center gap-2 lg:inset-x-auto lg:right-5 lg:bottom-5 lg:justify-items-end"
    >
      {messages.map((message) => (
        <div
          key={message.id}
          className={cx(
            "pointer-events-auto flex max-w-md items-start gap-2.5 rounded-panel border bg-surface py-1.5 pr-1.5 pl-3.5 shadow-float animate-enter",
            message.kind === "bad" && "border-bad",
          )}
        >
          {message.kind === "ok" ? (
            <CheckCircleIcon
              size={20}
              weight="fill"
              className="mt-2 shrink-0 text-ok"
              aria-hidden="true"
            />
          ) : (
            <WarningCircleIcon
              size={20}
              weight="fill"
              className="mt-2 shrink-0 text-bad"
              aria-hidden="true"
            />
          )}
          <p className="py-1.5">{message.text}</p>
          <IconButton icon={XIcon} label="Dismiss" size={16} onClick={() => dismiss(message.id)} />
        </div>
      ))}
    </div>
  );
}
