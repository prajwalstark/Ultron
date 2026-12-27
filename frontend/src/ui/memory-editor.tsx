import { useState } from "react";
import { queryClient, refreshReads, useAct } from "../api/queries";
import type { MemoryFile } from "../api/types";
import { count } from "../lib/format";
import { Button } from "./button";
import { Confirm } from "./dialog";
import { TextArea } from "./field";
import { Panel } from "./page";

const ABOUT: Record<string, { title: string; text: string; reset: string }> = {
  "SOUL.md": {
    title: "Personality",
    text: "How this teammate speaks and behaves. Only you can change it.",
    reset: "The personality text is deleted.",
  },
  "MEMORY.md": {
    title: "What it has learned",
    text: "Facts and lessons this teammate saved while working. It adds to this file itself; you can correct it.",
    reset: "This teammate forgets everything it has learned.",
  },
  "USER.md": {
    title: "About you",
    text: "Your preferences and situation. Every teammate reads this.",
    reset: "All teammates forget what they know about you.",
  },
  "PROJECT.md": {
    title: "Project notes",
    text: "Shared knowledge about this project. Every teammate working on it reads this.",
    reset: "The notes of this project are deleted.",
  },
};

/** Files start with a heading. That alone is not worth clearing or counting. */
export function hasNotes(content: string): boolean {
  return content.replace(/^#.*$/gm, "").trim() !== "";
}

export function MemoryEditor({ file, title }: { file: MemoryFile; title?: string }) {
  const about = ABOUT[file.file];
  const [text, setText] = useState(file.content);
  // What the text in the field is based on.
  const [base, setBase] = useState(file);
  const outdated = file.version !== base.version;
  // A teammate may add a note while this page is open. Take it over unless there are edits.
  if (outdated && (text === base.content || text === file.content)) {
    setBase(file);
    setText(file.content);
  }
  const path = { file: file.file, owner_id: file.owner_id };
  const refresh = ["GET /memory", "GET /memory/{file}/{owner_id}"] as const;
  const take = (next: MemoryFile) => {
    setBase(next);
    setText(next.content);
  };
  const save = useAct("PUT /memory/{file}/{owner_id}", {
    done: "Saved",
    quiet: true,
    refresh: [...refresh],
    onSuccess: take,
  });
  const reset = useAct("DELETE /memory/{file}/{owner_id}", {
    done: "Cleared",
    refresh: [...refresh],
    onSuccess: take,
  });
  const changed = text !== file.content;
  return (
    <Panel>
      <form
        className="grid gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(
            { path, body: { content: text, version: file.version } },
            { onError: () => refreshReads(queryClient, [...refresh]) },
          );
        }}
      >
        <TextArea
          label={title ?? about?.title ?? file.file}
          mono
          rows={6}
          value={text}
          maxLength={file.max_size}
          error={save.error?.message}
          hint={
            <>
              {about?.text} Stored as {file.file}, {text.length.toLocaleString()} of{" "}
              {count(file.max_size, "character")}.
            </>
          }
          onChange={(event) => setText(event.target.value)}
        />
        {outdated && (
          <div role="status" className="grid gap-2 rounded-control bg-inset px-3 py-2.5 text-sm">
            <p className="font-medium">This text changed while you were editing. It now says:</p>
            <p className="max-h-40 overflow-y-auto whitespace-pre-wrap text-muted">
              {file.content || "Nothing"}
            </p>
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          <Button look="primary" type="submit" busy={save.isPending} disabled={!changed}>
            {outdated ? "Replace with my text" : "Save"}
          </Button>
          {changed && <Button onClick={() => take(file)}>Discard changes</Button>}
          {hasNotes(file.content) && !changed && (
            <Confirm
              title={`Clear ${file.file}?`}
              text={`${about?.reset ?? "The text is deleted."} This cannot be undone.`}
              action="Clear"
              onConfirm={() => reset.mutateAsync({ path })}
            >
              {(open) => <Button onClick={open}>Clear</Button>}
            </Confirm>
          )}
        </div>
      </form>
    </Panel>
  );
}
