import { CheckIcon, CopyIcon, ImageIcon } from "@phosphor-icons/react";
import { type ComponentProps, memo, useEffect, useRef, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cx } from "../lib/cx";
import { toast } from "./toast";

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    toast.bad("The browser did not allow copying. Select the text and copy it by hand.");
    return false;
  }
}

export function CopyButton({
  text,
  label = "Copy",
}: {
  text: string | (() => string);
  label?: string;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const Mark = copied ? CheckIcon : CopyIcon;
  return (
    <button
      type="button"
      className="inline-flex min-h-8 items-center gap-1.5 rounded-control px-2 text-sm text-muted hover:bg-hover hover:text-ink pointer-coarse:min-h-11"
      onClick={async () => {
        if (!(await copyText(typeof text === "function" ? text() : text))) return;
        setCopied(true);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 2000);
      }}
    >
      <Mark size={16} aria-hidden="true" />
      {copied ? "Copied" : label}
    </button>
  );
}

/** A block of code or raw text with a copy button. It can be scrolled with the keyboard. */
export function CodeBlock({
  text,
  language = "",
  className,
}: {
  text: string;
  language?: string;
  className?: string;
}) {
  return (
    <div className={cx("overflow-hidden rounded-control border bg-inset", className)}>
      <div className="flex min-h-9 items-center justify-between border-b pr-1 pl-3 text-sm text-muted">
        <span>{language || "Text"}</span>
        <CopyButton text={text} />
      </div>
      <pre
        // biome-ignore lint/a11y/noNoninteractiveTabindex: keyboard users must be able to scroll it
        tabIndex={0}
        className="max-h-112 overflow-auto p-3 font-mono text-sm leading-relaxed"
      >
        <code>{text}</code>
      </pre>
    </div>
  );
}

function Pre({ children }: ComponentProps<"pre">) {
  const code = (children as { props?: { className?: string; children?: unknown } } | undefined)
    ?.props;
  const language = /language-([\w+#-]+)/.exec(code?.className ?? "")?.[1] ?? "";
  return <CodeBlock language={language} text={String(code?.children ?? "").replace(/\n$/, "")} />;
}

const COMPONENTS: Components = {
  pre: Pre,
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer noopener nofollow">
      {children}
    </a>
  ),
  // A picture from the web would tell its server that, and when, this was read.
  img: ({ src, alt }) => (
    <a
      href={typeof src === "string" ? src : "#"}
      target="_blank"
      rel="noreferrer noopener nofollow"
    >
      <ImageIcon size={16} className="mr-1 inline" aria-hidden="true" />
      {alt || "Picture"}
    </a>
  ),
  // One page has one main heading. Headings inside a text start a level lower.
  h1: ({ children }) => <h2>{children}</h2>,
  h2: ({ children }) => <h3>{children}</h3>,
  h3: ({ children }) => <h4>{children}</h4>,
};

/** Text from a teammate. HTML in it is shown as text, never run. */
export const Markdown = memo(function Markdown({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  return (
    <div className={cx("prose max-w-[72ch]", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
