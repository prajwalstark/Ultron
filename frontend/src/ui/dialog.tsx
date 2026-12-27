import { XIcon } from "@phosphor-icons/react";
import { Dialog as Radix } from "radix-ui";
import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { cx } from "../lib/cx";
import { Button, IconButton } from "./button";

interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children: ReactNode;
  /** Buttons that stay visible while the content scrolls. */
  footer?: ReactNode;
  wide?: boolean;
  /** Makes the content a form; the footer then holds its submit button. */
  onSubmit?: (() => void) | undefined;
}

/** A window over the page. On phones it comes up from the bottom edge. */
export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  wide = false,
  onSubmit,
}: DialogProps) {
  const body = (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
      {footer && (
        <div className="flex flex-wrap justify-end gap-2 border-t px-5 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          {footer}
        </div>
      )}
    </>
  );
  return (
    <Radix.Root open={open} onOpenChange={(next) => !next && onClose()}>
      <Radix.Portal>
        <Radix.Overlay className="fixed inset-0 z-40 bg-overlay" />
        <Radix.Content
          {...(description ? {} : { "aria-describedby": undefined })}
          className={cx(
            "fixed inset-x-0 bottom-0 z-50 flex max-h-[92dvh] flex-col rounded-t-panel bg-surface shadow-float animate-sheet",
            "md:inset-x-auto md:top-1/2 md:bottom-auto md:left-1/2 md:max-h-[86dvh] md:w-full md:-translate-x-1/2 md:-translate-y-1/2 md:rounded-panel md:animate-none",
            wide ? "md:max-w-3xl" : "md:max-w-lg",
          )}
        >
          <div className="flex items-start gap-4 border-b py-3 pr-3 pl-5">
            <div className="min-w-0 flex-1 py-1">
              <Radix.Title className="text-lg">{title}</Radix.Title>
              {description && (
                <Radix.Description className="text-sm text-muted">{description}</Radix.Description>
              )}
            </div>
            <Radix.Close asChild>
              <IconButton icon={XIcon} label="Close" />
            </Radix.Close>
          </div>
          {onSubmit ? (
            <form
              noValidate
              className="flex min-h-0 flex-1 flex-col"
              onSubmit={(event: FormEvent) => {
                event.preventDefault();
                event.stopPropagation();
                onSubmit();
              }}
            >
              {body}
            </form>
          ) : (
            body
          )}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}

interface ConfirmProps {
  title: string;
  /** What will happen, so the choice is an informed one. */
  text: ReactNode;
  action: string;
  onConfirm: () => Promise<unknown>;
  children: (open: () => void) => ReactNode;
}

/** Asks before something that cannot be taken back. */
export function Confirm({ title, text, action, onConfirm, children }: ConfirmProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const returnTo = useRef<Element | null>(null);
  const close = () => {
    setOpen(false);
    if (returnTo.current instanceof HTMLElement) returnTo.current.focus();
  };
  return (
    <>
      {children(() => {
        returnTo.current = document.activeElement;
        setOpen(true);
      })}
      <Dialog
        open={open}
        onClose={close}
        title={title}
        footer={
          <>
            <Button onClick={close}>Keep it</Button>
            <Button
              look="danger"
              busy={busy}
              onClick={() => {
                setBusy(true);
                onConfirm()
                  .then(close, () => undefined) // the failure is already on screen
                  .finally(() => setBusy(false));
              }}
            >
              {action}
            </Button>
          </>
        }
      >
        <div className="max-w-prose">{text}</div>
      </Dialog>
    </>
  );
}
