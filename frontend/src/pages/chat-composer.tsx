import { PaperPlaneRightIcon } from "@phosphor-icons/react";
import { type KeyboardEvent, useId, useMemo, useRef, useState } from "react";
import type { AgentOut } from "../api/types";
import { cx } from "../lib/cx";
import { list } from "../lib/format";
import { useAgents, useMedia } from "../lib/hooks";
import { AttachButton, AttachmentList, useUploads } from "../ui/attachments";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Flag } from "../ui/flag";

/** Unsent text, kept while the person looks at other pages. */
const drafts = new Map<string, string>();

/** The "@ad" that is being typed right before the cursor, if any. */
export function mentionAt(text: string, cursor: number): { start: number; query: string } | null {
  const match = /(^|[\s(])@([\w-]*)$/.exec(text.slice(0, cursor));
  if (!match) return null;
  const query = match[2] ?? "";
  return { start: cursor - query.length - 1, query };
}

interface ComposerProps {
  draftKey: string;
  members: AgentOut[];
  busy: boolean;
  error: string;
  /** Says why nothing can be sent yet. */
  disabledText?: string;
  /** Resolves to true when the message was sent. The text stays in the field otherwise. */
  onSend: (content: string, attachmentIds: string[]) => Promise<boolean>;
}

export function Composer({
  draftKey,
  members,
  busy,
  error,
  disabledText = "",
  onSend,
}: ComposerProps) {
  const [text, setText] = useState(() => drafts.get(draftKey) ?? "");
  const [cursor, setCursor] = useState(0);
  const [picked, setPicked] = useState(0);
  const [closed, setClosed] = useState(false);
  const [dragging, setDragging] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const uploads = useUploads();
  const { agents } = useAgents();
  const touch = useMedia("(pointer: coarse)");
  const listId = useId();

  const mention = closed ? null : mentionAt(text, cursor);
  const matches = useMemo(() => {
    if (!mention) return [];
    const query = mention.query.toLowerCase();
    const inChat = new Set(members.map((m) => m.id));
    return agents
      .filter(
        (a) => a.handle.toLowerCase().startsWith(query) || a.name.toLowerCase().startsWith(query),
      )
      .sort((a, b) => Number(inChat.has(b.id)) - Number(inChat.has(a.id)))
      .slice(0, 6);
  }, [mention, agents, members]);
  const open = matches.length > 0;
  const active = matches[Math.min(picked, matches.length - 1)];

  const change = (value: string) => {
    setText(value);
    if (value) drafts.set(draftKey, value);
    else drafts.delete(draftKey);
  };
  const complete = (agent: AgentOut) => {
    if (!mention) return;
    const before = `${text.slice(0, mention.start)}@${agent.handle} `;
    change(before + text.slice(cursor));
    setCursor(before.length);
    setPicked(0);
    requestAnimationFrame(() => {
      field.current?.focus();
      field.current?.setSelectionRange(before.length, before.length);
    });
  };
  const ready =
    !disabledText && !busy && !uploads.busy && (text.trim() !== "" || uploads.ready.length > 0);
  const send = async () => {
    if (!ready) return;
    if (await onSend(text.trim(), uploads.ready)) {
      change("");
      uploads.clear();
    }
    field.current?.focus();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return; // an input method is still building a word
    if (open && active) {
      const move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (move) {
        event.preventDefault();
        setPicked((picked + move + matches.length) % matches.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        complete(active);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setClosed(true);
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey && !touch) {
      event.preventDefault();
      void send();
    }
  };
  const names = list(members.map((m) => m.name));
  return (
    <form
      className={cx(
        "border-t bg-surface px-3 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:px-8 md:pb-5",
        dragging && "bg-accent-soft",
      )}
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDragging(false);
        uploads.add(event.dataTransfer.files);
      }}
    >
      <div className="relative mx-auto grid max-w-3xl gap-2">
        {error && <ErrorText>{error}</ErrorText>}
        <AttachmentList uploads={uploads} />
        {open && (
          <div
            id={listId}
            role="listbox"
            aria-label="Teammates"
            className="absolute bottom-full left-0 z-20 mb-1 w-72 max-w-full overflow-hidden rounded-panel border bg-surface p-1.5 shadow-float"
          >
            {matches.map((agent, i) => (
              // biome-ignore lint/a11y/useKeyWithClickEvents: the text field handles the keys
              <div
                key={agent.id}
                id={`${listId}-${agent.id}`}
                role="option"
                tabIndex={-1}
                aria-selected={agent === active}
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => setPicked(i)}
                onClick={() => complete(agent)}
                className={cx(
                  "flex min-h-11 cursor-pointer items-center gap-2.5 rounded-control px-2.5 md:min-h-9",
                  agent === active && "bg-hover",
                )}
              >
                <Flag avatar={agent.avatar} size={22} />
                <span className="min-w-0 flex-1 truncate">{agent.name}</span>
                <span className="text-sm text-muted">@{agent.handle}</span>
              </div>
            ))}
          </div>
        )}
        <div className="flex items-end gap-1 rounded-panel border border-control bg-surface p-1.5 focus-within:outline-2 focus-within:outline-offset-1 focus-within:outline-accent">
          <AttachButton uploads={uploads} iconOnly />
          <textarea
            ref={field}
            rows={1}
            aria-label={names ? `Message to ${names}` : "Message"}
            aria-controls={open ? listId : undefined}
            aria-activedescendant={open && active ? `${listId}-${active.id}` : undefined}
            aria-autocomplete="list"
            autoComplete="off"
            value={text}
            placeholder={
              disabledText ||
              (members.length > 1
                ? `Message ${names}. Use @ to choose who answers`
                : `Message ${names}`)
            }
            onChange={(event) => {
              change(event.target.value);
              setCursor(event.target.selectionStart);
              setClosed(false);
              setPicked(0);
            }}
            onSelect={(event) => setCursor(event.currentTarget.selectionStart)}
            onPaste={(event) => {
              if (event.clipboardData.files.length === 0) return;
              event.preventDefault();
              uploads.add(event.clipboardData.files);
            }}
            onKeyDown={onKeyDown}
            className="field-sizing-content max-h-[40vh] min-h-11 flex-1 resize-none bg-transparent px-2 py-2.5 outline-none placeholder:text-muted md:min-h-9 md:py-1.5"
          />
          <Button
            look="primary"
            type="submit"
            icon={PaperPlaneRightIcon}
            busy={busy}
            disabled={!ready}
            className="md:min-h-9"
          >
            <span className="max-sm:sr-only">Send</span>
          </Button>
        </div>
        <p className="hidden text-xs text-muted md:block">
          Enter sends, Shift and Enter starts a new line. Teammates can be wrong; check what
          matters.
        </p>
      </div>
    </form>
  );
}
