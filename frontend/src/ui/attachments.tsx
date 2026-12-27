import { FileIcon, PaperclipIcon, XIcon } from "@phosphor-icons/react";
import { useCallback, useRef, useState } from "react";
import { call, messageOf, urlOf } from "../api/client";
import type { AttachmentOut } from "../api/types";
import { size } from "../lib/format";
import { Button, IconButton } from "./button";
import { toast } from "./toast";

interface Upload {
  key: number;
  file: File;
  done?: AttachmentOut;
  error?: string;
}

export interface Uploads {
  items: Upload[];
  /** Ids of the files that arrived. */
  ready: string[];
  busy: boolean;
  add: (files: Iterable<File>) => void;
  remove: (key: number) => void;
  retry: (key: number) => void;
  clear: () => void;
}

let counter = 0;

/** Files are sent as soon as they are picked, so sending the message itself is instant. */
export function useUploads(): Uploads {
  const [items, setItems] = useState<Upload[]>([]);

  const send = useCallback((upload: Upload) => {
    const change = (part: Partial<Upload>) =>
      setItems((all) => all.map((i) => (i.key === upload.key ? { ...i, ...part } : i)));
    const body = new FormData();
    body.append("file", upload.file);
    call("POST /attachments", { body }).then(
      (done) => change({ done }),
      (error: unknown) => change({ error: messageOf(error) }),
    );
  }, []);

  return {
    items,
    ready: items.flatMap((i) => (i.done ? [i.done.id] : [])),
    busy: items.some((i) => !i.done && !i.error),
    add: (files) => {
      const fresh = [...files].map((file) => {
        counter += 1;
        return { key: counter, file };
      });
      setItems((all) => [...all, ...fresh]);
      for (const upload of fresh) send(upload);
    },
    remove: (key) => {
      const found = items.find((i) => i.key === key);
      setItems((all) => all.filter((i) => i.key !== key));
      if (found?.done)
        call("DELETE /attachments/{attachment_id}", {
          path: { attachment_id: found.done.id },
        }).catch((error: unknown) => toast.bad(messageOf(error)));
    },
    retry: (key) => {
      const found = items.find((i) => i.key === key);
      if (!found) return;
      const { error: _, ...again } = found;
      setItems((all) => all.map((i) => (i.key === key ? again : i)));
      send(again);
    },
    clear: () => setItems([]),
  };
}

export function AttachButton({
  uploads,
  iconOnly = false,
}: {
  uploads: Uploads;
  iconOnly?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          uploads.add(event.target.files ?? []);
          event.target.value = "";
        }}
      />
      {iconOnly ? (
        <IconButton
          icon={PaperclipIcon}
          label="Attach files"
          onClick={() => input.current?.click()}
        />
      ) : (
        <Button look="quiet" icon={PaperclipIcon} onClick={() => input.current?.click()}>
          Attach files
        </Button>
      )}
    </>
  );
}

export function AttachmentList({ uploads }: { uploads: Uploads }) {
  if (uploads.items.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-2">
      {uploads.items.map((item) => (
        <li
          key={item.key}
          className="flex max-w-full items-center gap-2 rounded-control border bg-inset pl-2.5"
        >
          <FileIcon size={18} className="shrink-0 text-muted" aria-hidden="true" />
          <span className="min-w-0">
            <span className="block truncate text-sm font-medium">{item.file.name}</span>
            <span className="block text-xs text-muted">
              {item.error ? (
                <span className="text-bad">{item.error}</span>
              ) : !item.done ? (
                "Uploading"
              ) : item.done.readable ? (
                size(item.file.size)
              ) : (
                `${size(item.file.size)}, no readable text`
              )}
            </span>
          </span>
          {item.error && (
            <Button small look="quiet" onClick={() => uploads.retry(item.key)}>
              Retry
            </Button>
          )}
          <IconButton
            icon={XIcon}
            size={16}
            label={`Remove ${item.file.name}`}
            onClick={() => uploads.remove(item.key)}
          />
        </li>
      ))}
    </ul>
  );
}

/** Files that belong to a message or a task. */
export function FileLinks({ files }: { files: AttachmentOut[] }) {
  if (files.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-2">
      {files.map((file) => (
        <li key={file.id} className="max-w-full">
          <a
            href={urlOf("GET /attachments/{attachment_id}/download", {
              path: { attachment_id: file.id },
            })}
            download={file.filename}
            className="flex min-h-11 items-center gap-2 rounded-control border bg-surface px-2.5 hover:bg-hover md:min-h-9"
          >
            <FileIcon size={18} className="shrink-0 text-muted" aria-hidden="true" />
            <span className="truncate text-sm font-medium">{file.filename}</span>
            <span className="shrink-0 text-xs text-muted">{size(file.size)}</span>
          </a>
        </li>
      ))}
    </ul>
  );
}
