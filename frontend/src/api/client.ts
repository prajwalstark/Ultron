import type { Endpoints } from "./types";

export type Endpoint = keyof Endpoints;
type Params<Path extends string> = Path extends `${string}{${infer Name}}${infer Rest}`
  ? Name | Params<Rest>
  : never;
type PathOf<E extends Endpoint> = [Params<E>] extends [never]
  ? { path?: undefined }
  : { path: Record<Params<E>, string> };
type QueryOf<E extends Endpoint> = Endpoints[E]["query"] extends undefined
  ? { query?: undefined }
  : { query?: Endpoints[E]["query"] };
type BodyOf<E extends Endpoint> = Endpoints[E]["body"] extends undefined
  ? { body?: undefined }
  : { body: Endpoints[E]["body"] };

export type Options<E extends Endpoint> = PathOf<E> & QueryOf<E>;
export type CallOptions<E extends Endpoint> = Options<E> & BodyOf<E> & { signal?: AbortSignal };
export type Answer<E extends Endpoint> = Endpoints[E]["response"];

export class ApiError extends Error {
  readonly status: number;
  /** Messages for single form fields. */
  readonly fields: Record<string, string>;

  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fields = fields;
  }
}

/** The address of an endpoint, with path and query parameters filled in. */
export function urlOf(
  endpoint: string,
  options: { path?: Record<string, string> | undefined; query?: object | undefined } = {},
): string {
  const [, template = ""] = endpoint.split(" ");
  const path = template.replace(/\{(\w+)\}/g, (_, name: string) =>
    encodeURIComponent(options.path?.[name] ?? ""),
  );
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(options.query ?? {}))
    if (value !== undefined && value !== null && value !== "") query.set(name, String(value));
  const search = query.toString();
  return `/api${path}${search ? `?${search}` : ""}`;
}

async function failure(response: Response): Promise<ApiError> {
  let message = `The server answered with an error (${response.status}).`;
  let fields: Record<string, string> = {};
  try {
    const problem: unknown = await response.json();
    if (problem && typeof problem === "object") {
      if ("detail" in problem && typeof problem.detail === "string") message = problem.detail;
      if ("errors" in problem && problem.errors && typeof problem.errors === "object")
        fields = Object.fromEntries(
          Object.entries(problem.errors).map(([name, text]) => [name, String(text)]),
        );
    }
  } catch {
    // Not JSON, for example a page from a proxy. The status code has to do.
  }
  return new ApiError(response.status, message, fields);
}

let onSignedOut: () => void = () => undefined;
/** Called when the server no longer accepts the session. */
export function whenSignedOut(callback: () => void): void {
  onSignedOut = callback;
}

export async function call<E extends Endpoint>(
  endpoint: E,
  ...[options]: Record<never, never> extends CallOptions<E>
    ? [options?: CallOptions<E>]
    : [options: CallOptions<E>]
): Promise<Answer<E>> {
  const { path, query, body, signal } = (options ?? {}) as {
    path?: Record<string, string>;
    query?: object;
    body?: unknown;
    signal?: AbortSignal;
  };
  const [method = "GET"] = endpoint.split(" ");
  const form = body instanceof FormData;
  let response: Response;
  try {
    response = await fetch(urlOf(endpoint, { path, query }), {
      method,
      credentials: "same-origin",
      headers: {
        "X-OpenTeammate": "1",
        ...(body !== undefined && !form ? { "Content-Type": "application/json" } : {}),
      },
      ...(body !== undefined ? { body: form ? body : JSON.stringify(body) } : {}),
      ...(signal ? { signal } : {}),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "The server cannot be reached. Check that OpenTeammate is running.");
  }
  if (!response.ok) {
    const error = await failure(response);
    if (response.status === 401 && !endpoint.startsWith("POST /auth/")) onSignedOut();
    throw error;
  }
  return (await response.json()) as Answer<E>;
}

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
