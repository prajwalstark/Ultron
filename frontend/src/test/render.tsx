import { QueryClientProvider } from "@tanstack/react-query";
import { type RenderResult, render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { type Mock, vi } from "vitest";
import { queryClient } from "../api/queries";

/** Answers by "METHOD /path". Anything else gets the 404 the server would send. */
export function serve(
  routes: Record<string, { status?: number; body: unknown }>,
): Mock<typeof fetch> {
  const mock = vi.fn<typeof fetch>(async (input, init) => {
    const { pathname } = new URL(String(input), "http://localhost");
    const route = routes[`${init?.method ?? "GET"} ${pathname}`];
    const status = route?.status ?? (route ? 200 : 404);
    return new Response(
      JSON.stringify(route?.body ?? { title: "Not Found", status: 404, detail: "Not found" }),
      {
        status,
        headers: {
          "content-type": status < 400 ? "application/json" : "application/problem+json",
        },
      },
    );
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

export function show(node: ReactNode): RenderResult {
  return render(node, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>{children}</MemoryRouter>
      </QueryClientProvider>
    ),
  });
}
