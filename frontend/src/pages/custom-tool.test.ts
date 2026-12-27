import { describe, expect, it } from "vitest";
import { placeholders, toolName } from "./custom-tool";

describe("toolName", () => {
  it.each([
    ["Look up an order", "look_up_an_order"],
    ["  2nd try: Größe!  ", "nd_try_gr_e"],
    ["---", ""],
    ["a".repeat(60), "a".repeat(40)],
  ])("makes %j callable for a model", (text, name) => {
    expect(toolName(text)).toBe(name);
  });
  it("only makes names that the server accepts", () => {
    expect(toolName("Look up an order")).toMatch(/^[a-z][a-z0-9_]{1,39}$/);
  });
});

describe("placeholders", () => {
  it("finds each name in braces once", () => {
    expect(placeholders("https://x.example/{shop}/orders/{order}?again={shop}")).toEqual([
      "shop",
      "order",
    ]);
    expect(placeholders("https://x.example/{Not Valid}/{}")).toEqual([]);
  });
});
