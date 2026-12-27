import {
  BellIcon,
  ChatCircleDotsIcon,
  ClockCounterClockwiseIcon,
  DotsThreeOutlineIcon,
  FlagIcon,
  GearSixIcon,
  HouseIcon,
  type Icon,
  LightningIcon,
  ListChecksIcon,
  PlugsConnectedIcon,
  PlusIcon,
  PuzzlePieceIcon,
  SignOutIcon,
  WifiSlashIcon,
} from "@phosphor-icons/react";
import { Popover } from "radix-ui";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useMatch, useNavigate } from "react-router";
import { useAct, useGet } from "./api/queries";
import { cx } from "./lib/cx";
import { useAgents, useMe } from "./lib/hooks";
import { useLive } from "./lib/live";
import { NewTask, useNewTask } from "./pages/new-task";
import { Button, IconButton } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { PresenceFlag, presenceOf } from "./ui/flag";
import { Time } from "./ui/page";

interface Place {
  to: string;
  label: string;
  icon: Icon;
}

const PLACES: Place[] = [
  { to: "/", label: "Overview", icon: HouseIcon },
  { to: "/chat", label: "Chat", icon: ChatCircleDotsIcon },
  { to: "/teammates", label: "Teammates", icon: FlagIcon },
  { to: "/tasks", label: "Tasks", icon: ListChecksIcon },
  { to: "/automations", label: "Automations", icon: LightningIcon },
  { to: "/integrations", label: "Integrations", icon: PlugsConnectedIcon },
  { to: "/mcp", label: "MCP servers", icon: PuzzlePieceIcon },
  { to: "/activity", label: "Activity", icon: ClockCounterClockwiseIcon },
  { to: "/settings", label: "Settings", icon: GearSixIcon },
];
const ON_PHONE = ["/", "/chat", "/tasks"];

function Logo({ size = 26 }: { size?: number }) {
  return <img src="/icon.svg" alt="" width={size} height={size} />;
}

export function Shell({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const main = useRef<HTMLElement>(null);
  const first = useRef(true);
  const task = useNewTask();
  // A conversation fills the whole screen of a phone.
  const thread = useMatch("/chat/:id") !== null;
  const section = pathname.split("/").slice(0, 2).join("/");

  // A new page starts at the top, and screen readers continue there.
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs when the section changes
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  }, [section]);

  return (
    <div
      className={cx("lg:grid lg:min-h-dvh lg:grid-cols-[16rem_minmax(0,1fr)]", thread && "thread")}
    >
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-60 focus:rounded-control focus:bg-primary focus:px-4 focus:py-2 focus:text-on-primary"
      >
        Skip to the content
      </a>
      <Sidebar />
      <TopBar />
      <main
        id="main"
        ref={main}
        tabIndex={-1}
        className="min-w-0 bg-ground pb-14 outline-none in-[.thread]:pb-0 lg:pb-0"
      >
        <Offline />
        {children}
      </main>
      <BottomBar />
      {task.open && <NewTask />}
    </div>
  );
}

function Offline() {
  const connected = useLive((state) => state.connected);
  if (connected) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2 border-b bg-inset px-4 py-2 text-sm md:px-8"
    >
      <WifiSlashIcon size={18} aria-hidden="true" />
      Connection lost. Trying again; what you see may be out of date.
    </div>
  );
}

function useWaiting(): number {
  const { data } = useGet("GET /counts", undefined, { every: 60_000 });
  return (data?.approvals ?? 0) + (data?.attention ?? 0);
}

function NeedsYou({ onNavigate }: { onNavigate?: () => void }) {
  const waiting = useWaiting();
  return (
    <NavLink
      to="/approvals"
      {...(onNavigate ? { onClick: onNavigate } : {})}
      className={({ isActive }) =>
        cx(
          "flex min-h-11 items-center justify-between gap-2 rounded-control px-3 font-semibold lg:min-h-10",
          waiting > 0 ? "bg-signal text-on-signal hover:bg-signal-hover" : "hover:bg-hover",
          isActive && waiting === 0 && "bg-surface",
        )
      }
    >
      Needs you
      <span className={cx("tabular-nums", waiting === 0 && "font-normal text-muted")}>
        {waiting === 0 ? "Nothing" : waiting}
      </span>
    </NavLink>
  );
}

function PlaceLink({ place, onNavigate }: { place: Place; onNavigate?: () => void }) {
  return (
    <NavLink
      to={place.to}
      end={place.to === "/"}
      {...(onNavigate ? { onClick: onNavigate } : {})}
      className={({ isActive }) =>
        cx(
          "flex min-h-11 items-center gap-3 rounded-control px-3 lg:min-h-9",
          isActive
            ? "bg-surface font-semibold text-ink"
            : "text-muted hover:bg-hover hover:text-ink",
        )
      }
    >
      <place.icon size={20} aria-hidden="true" />
      {place.label}
    </NavLink>
  );
}

function Sidebar() {
  const { show } = useNewTask();
  return (
    <header className="hidden border-r bg-ground lg:block">
      <div className="sticky top-0 flex h-dvh flex-col gap-4 overflow-y-auto px-3 pt-4 pb-2">
        <div className="flex items-center justify-between pl-2">
          <Link to="/" className="flex items-center gap-2.5 rounded-control text-lg font-bold">
            <Logo />
            OpenTeammate
          </Link>
          <Notifications />
        </div>
        <div className="grid gap-1.5">
          <Button look="primary" icon={PlusIcon} onClick={() => show()}>
            New task
          </Button>
          <NeedsYou />
        </div>
        <nav aria-label="Main">
          <ul className="grid gap-0.5">
            {PLACES.map((place) => (
              <li key={place.to}>
                <PlaceLink place={place} />
              </li>
            ))}
          </ul>
        </nav>
        <Crew />
        <Account />
      </div>
    </header>
  );
}

function Crew({ onNavigate }: { onNavigate?: () => void }) {
  const { agents } = useAgents();
  if (agents.length === 0) return <div className="flex-1" />;
  return (
    <nav aria-label="Your team" className="min-h-28 flex-1 overflow-y-auto border-t pt-3">
      <ul className="grid gap-0.5">
        {agents.map((agent) => (
          <li key={agent.id}>
            <Link
              to={`/chat?with=${agent.id}`}
              {...(onNavigate ? { onClick: onNavigate } : {})}
              title={`Chat with ${agent.name}`}
              className="flex min-h-11 items-center gap-3 rounded-control px-3 hover:bg-hover lg:min-h-10"
            >
              <PresenceFlag agent={agent} size={22} />
              <span className="min-w-0 flex-1 truncate">{agent.name}</span>
              <span className="text-sm text-muted">{presenceOf(agent)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function Account() {
  const me = useMe();
  const signOut = useAct("POST /auth/logout", {
    onSuccess: async () => {
      if ("caches" in window) for (const name of await caches.keys()) await caches.delete(name);
      // A full load drops everything that was in memory.
      location.assign("/");
    },
  });
  return (
    <div className="flex items-center justify-between border-t pt-2 pl-3">
      <Link
        to="/settings/account"
        className="min-w-0 truncate rounded-control font-medium hover:underline"
      >
        {me.name}
      </Link>
      <IconButton icon={SignOutIcon} label="Sign out" onClick={() => signOut.mutate({})} />
    </div>
  );
}

function TopBar() {
  return (
    <header className="sticky top-0 z-30 flex items-center justify-between border-b bg-ground py-1 pr-2 pl-4 pt-[max(0.25rem,env(safe-area-inset-top))] in-[.thread]:hidden lg:hidden">
      <Link to="/" className="flex min-h-11 items-center gap-2 font-bold">
        <Logo size={22} />
        OpenTeammate
      </Link>
      <Notifications />
    </header>
  );
}

function BottomBar() {
  const waiting = useWaiting();
  const [more, setMore] = useState(false);
  const { show } = useNewTask();
  const tab = "flex min-h-14 flex-col items-center justify-center gap-0.5 text-xs font-medium";
  const close = () => setMore(false);
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t bg-surface pb-[env(safe-area-inset-bottom)] in-[.thread]:hidden lg:hidden"
    >
      {PLACES.filter((p) => ON_PHONE.includes(p.to)).map((place) => (
        <NavLink
          key={place.to}
          to={place.to}
          end={place.to === "/"}
          className={({ isActive }) => cx(tab, isActive ? "text-ink" : "text-muted")}
        >
          {({ isActive }) => (
            <>
              <place.icon size={22} weight={isActive ? "fill" : "regular"} aria-hidden="true" />
              {place.label}
            </>
          )}
        </NavLink>
      ))}
      <NavLink
        to="/approvals"
        className={({ isActive }) => cx(tab, isActive ? "text-ink" : "text-muted")}
      >
        <span
          className={cx(
            "grid h-5.5 min-w-8 place-items-center rounded-full px-2 text-sm font-bold tabular-nums",
            waiting > 0 ? "bg-signal text-on-signal" : "border-2 border-control text-muted",
          )}
        >
          {waiting}
        </span>
        Needs you
      </NavLink>
      <button type="button" className={cx(tab, "text-muted")} onClick={() => setMore(true)}>
        <DotsThreeOutlineIcon size={22} aria-hidden="true" />
        More
      </button>
      <Dialog open={more} onClose={close} title="Menu">
        <div className="grid gap-4">
          <Button
            look="primary"
            icon={PlusIcon}
            onClick={() => {
              close();
              show();
            }}
          >
            New task
          </Button>
          <ul className="grid grid-cols-2 gap-1">
            {PLACES.filter((p) => !ON_PHONE.includes(p.to)).map((place) => (
              <li key={place.to}>
                <PlaceLink place={place} onNavigate={close} />
              </li>
            ))}
          </ul>
          <Crew onNavigate={close} />
          <Account />
        </div>
      </Dialog>
    </nav>
  );
}

function Notifications() {
  const { data } = useGet("GET /notifications");
  const [open, setOpen] = useState(false);
  const read = useAct("POST /notifications/read");
  const navigate = useNavigate();
  const items = data ?? [];
  const unread = items.filter((n) => !n.read_at);
  return (
    <Popover.Root
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        // Closing the list means it was seen.
        if (!next && unread.length > 0) read.mutate({ body: { ids: unread.map((n) => n.id) } });
      }}
    >
      <Popover.Trigger asChild>
        <button
          type="button"
          aria-label={unread.length > 0 ? `Notifications, ${unread.length} new` : "Notifications"}
          className="relative grid size-11 place-items-center rounded-control text-muted hover:bg-hover hover:text-ink lg:size-9"
        >
          <BellIcon size={20} aria-hidden="true" />
          {unread.length > 0 && (
            <span className="absolute top-1.5 right-1.5 size-2.5 rounded-full border-2 border-ground bg-accent" />
          )}
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="start"
          collisionPadding={12}
          sideOffset={4}
          aria-label="Notifications"
          className="z-50 max-h-[70dvh] w-[min(24rem,calc(100vw-1.5rem))] overflow-y-auto rounded-panel border bg-surface shadow-float animate-enter"
        >
          <h2 className="border-b px-4 py-3 font-semibold">Notifications</h2>
          {items.length === 0 ? (
            <p className="px-4 py-6 text-muted">
              Nothing yet. Finished tasks and requests for approval appear here.
            </p>
          ) : (
            <ul className="divide-y">
              {items.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="grid w-full gap-0.5 px-4 py-3 text-left hover:bg-hover"
                    onClick={() => {
                      setOpen(false);
                      if (!item.read_at) read.mutate({ body: { ids: [item.id] } });
                      if (item.link.startsWith("/")) void navigate(item.link);
                    }}
                  >
                    <span className={cx("line-clamp-2", !item.read_at && "font-semibold")}>
                      {!item.read_at && <span className="sr-only">New: </span>}
                      {item.title}
                    </span>
                    {item.body && (
                      <span className="line-clamp-2 text-sm text-muted">{item.body}</span>
                    )}
                    <Time at={item.created_at} className="text-sm text-muted" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
