import { describe, expect, it } from "vitest";
import { mentionAt } from "./chat-composer";

describe("mentionAt", () => {
  it("finds the name that is being typed", () => {
    expect(mentionAt("Hello @no", 9)).toEqual({ start: 6, query: "no" });
    expect(mentionAt("@", 1)).toEqual({ start: 0, query: "" });
    expect(mentionAt("(@ada", 5)).toEqual({ start: 1, query: "ada" });
  });
  it("uses the text before the cursor only", () => {
    expect(mentionAt("@ada and @noor", 4)).toEqual({ start: 0, query: "ada" });
    expect(mentionAt("@ada and", 8)).toBeNull();
  });
  it("leaves email addresses alone", () => {
    expect(mentionAt("ana@example", 11)).toBeNull();
  });
});
