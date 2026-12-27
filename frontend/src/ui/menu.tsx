import type { Icon } from "@phosphor-icons/react";
import { DotsThreeIcon } from "@phosphor-icons/react";
import { DropdownMenu as Radix } from "radix-ui";
import type { ReactNode } from "react";
import { cx } from "../lib/cx";
import { IconButton } from "./button";

export interface MenuItem {
  label: string;
  icon?: Icon;
  onSelect: () => void;
  danger?: boolean;
  disabled?: boolean;
}

interface MenuProps {
  label: string;
  items: (MenuItem | false | null | undefined)[];
  trigger?: ReactNode;
}

export function Menu({ label, items, trigger }: MenuProps) {
  return (
    <Radix.Root>
      <Radix.Trigger asChild>
        {trigger ?? <IconButton icon={DotsThreeIcon} label={label} />}
      </Radix.Trigger>
      <Radix.Portal>
        <Radix.Content
          align="end"
          sideOffset={4}
          collisionPadding={12}
          className="z-50 min-w-48 rounded-panel border bg-surface p-1.5 shadow-float animate-enter"
        >
          {items.map(
            (item) =>
              item && (
                <Radix.Item
                  key={item.label}
                  disabled={item.disabled ?? false}
                  onSelect={item.onSelect}
                  className={cx(
                    "flex min-h-11 cursor-pointer items-center gap-2.5 rounded-control px-2.5 outline-none select-none data-highlighted:bg-hover md:min-h-9",
                    "data-disabled:cursor-not-allowed data-disabled:opacity-50",
                    item.danger && "text-bad",
                  )}
                >
                  {item.icon && <item.icon size={18} aria-hidden="true" />}
                  {item.label}
                </Radix.Item>
              ),
          )}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
