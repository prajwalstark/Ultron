import { useEffect, useMemo, useState } from "react";
import { useGet } from "../api/queries";
import type { AgentOut, UserOut } from "../api/types";

export function useAgents(): { agents: AgentOut[]; byId: Map<string, AgentOut>; loading: boolean } {
  const { data, isPending } = useGet("GET /agents", { query: { archived: true } });
  return useMemo(() => {
    const all = data ?? [];
    return {
      agents: all.filter((a) => !a.archived_at),
      byId: new Map(all.map((a) => [a.id, a])),
      loading: isPending,
    };
  }, [data, isPending]);
}

export function useMe(): UserOut {
  const { data } = useGet("GET /auth/state");
  if (!data?.user) throw new Error("useMe needs a signed-in user");
  return data.user;
}

export function useTitle(title: string): void {
  useEffect(() => {
    document.title = title ? `${title} – OpenTeammate` : "OpenTeammate";
  }, [title]);
}

export function useMedia(query: string): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [query]);
  return matches;
}

/** The value once it has not changed for a moment. */
export function useSettled<T>(value: T, delay = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/** Re-render every so often, so "3 minutes ago" stays true. */
export function useNow(every = 30_000): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), every);
    return () => clearInterval(timer);
  }, [every]);
  return now;
}
