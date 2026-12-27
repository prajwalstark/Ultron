import {
  QueryClient,
  type UseMutationResult,
  type UseQueryResult,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { toast } from "../ui/toast";
import {
  type Answer,
  ApiError,
  type CallOptions,
  call,
  type Endpoint,
  messageOf,
  type Options,
} from "./client";

type Reads = Extract<Endpoint, `GET ${string}`>;
type Writes = Exclude<Endpoint, Reads>;

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: (count, error) =>
        count < 2 && error instanceof ApiError && (error.status === 0 || error.status >= 500),
    },
  },
});

export function keyOf<E extends Reads>(endpoint: E, options?: Options<E>): unknown[] {
  return [endpoint, options?.path ?? {}, options?.query ?? {}];
}

interface GetExtras<E extends Reads> {
  enabled?: boolean;
  /** Milliseconds between checks. Live updates cover most screens, so this is rarely needed. */
  every?: number | false | ((data: Answer<E> | undefined) => number | false);
  keep?: boolean;
}

/** Read an endpoint. The answer is shared between components and refreshed by live updates. */
export function useGet<E extends Reads>(
  endpoint: E,
  options?: Options<E>,
  { enabled = true, every = false, keep = false }: GetExtras<E> = {},
): UseQueryResult<Answer<E>> {
  return useQuery<Answer<E>>({
    queryKey: keyOf(endpoint, options),
    queryFn: ({ signal }) =>
      (call as (e: Endpoint, o: unknown) => Promise<Answer<E>>)(endpoint, { ...options, signal }),
    enabled,
    refetchInterval: (query) => (typeof every === "function" ? every(query.state.data) : every),
    ...(keep ? { placeholderData: (previous) => previous as never } : {}),
  });
}

interface ActExtras<E extends Writes> {
  /** Shown when it worked. */
  done?: string | ((answer: Answer<E>) => string);
  onSuccess?: (answer: Answer<E>) => void;
  /** Reads to refresh, on top of what live updates announce. */
  refresh?: Reads[];
  /** Set for forms that show the error next to the fields. */
  quiet?: boolean;
}

/** Change something. Failures appear as a message unless the caller shows them itself. */
export function useAct<E extends Writes>(
  endpoint: E,
  { done, onSuccess, refresh = [], quiet = false }: ActExtras<E> = {},
): UseMutationResult<Answer<E>, Error, CallOptions<E>> {
  const client = useQueryClient();
  return useMutation<Answer<E>, Error, CallOptions<E>>({
    mutationFn: (options) =>
      (call as (e: Endpoint, o: unknown) => Promise<Answer<E>>)(endpoint, options),
    onSuccess: async (answer) => {
      if (done) toast.ok(typeof done === "function" ? done(answer) : done);
      onSuccess?.(answer);
      await refreshReads(client, refresh);
    },
    onError: (error) => {
      if (!quiet) toast.bad(messageOf(error));
    },
  });
}

export async function refreshReads(client: QueryClient, endpoints: Reads[]): Promise<void> {
  if (endpoints.length === 0) return;
  const wanted = new Set<unknown>(endpoints);
  await client.invalidateQueries({ predicate: (query) => wanted.has(query.queryKey[0]) });
}
