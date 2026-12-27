import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MemoryFile } from "../api/types";
import { serve, show } from "../test/render";
import { hasNotes, MemoryEditor } from "./memory-editor";

const file = (content: string): MemoryFile => ({
  file: "USER.md",
  owner_id: "u1",
  owner_name: "Sam",
  content,
  size: content.length,
  max_size: 1000,
  version: `v${content.length}`,
});

describe("MemoryEditor", () => {
  it("takes over notes that a teammate adds while nothing was typed", () => {
    serve({});
    const { rerender } = show(<MemoryEditor file={file("Likes tea")} />);
    rerender(<MemoryEditor file={file("Likes tea and maps")} />);
    expect(screen.getByRole("textbox")).toHaveValue("Likes tea and maps");
  });

  it("does not lose typed text when a teammate adds a note", async () => {
    serve({});
    const { rerender } = show(<MemoryEditor file={file("Likes tea")} />);
    await userEvent.type(screen.getByRole("textbox"), ", hates coffee");
    rerender(<MemoryEditor file={file("Likes tea and maps")} />);
    expect(screen.getByRole("textbox")).toHaveValue("Likes tea, hates coffee");
    expect(screen.getByRole("status")).toHaveTextContent("Likes tea and maps");
    await userEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.getByRole("textbox")).toHaveValue("Likes tea and maps");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("keeps the text when saving fails", async () => {
    serve({
      "PUT /api/memory/USER.md/u1": {
        status: 422,
        body: { title: "Unprocessable", status: 422, detail: "Too long" },
      },
    });
    show(<MemoryEditor file={file("Likes tea")} />);
    await userEvent.type(screen.getByRole("textbox"), " and maps");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too long");
    expect(screen.getByRole("textbox")).toHaveValue("Likes tea and maps");
  });
});

describe("hasNotes", () => {
  it("does not count the heading a new file starts with", () => {
    expect(hasNotes("# Memory\n")).toBe(false);
    expect(hasNotes("# Memory\n\n- Likes tea")).toBe(true);
  });
});
