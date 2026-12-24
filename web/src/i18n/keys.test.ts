import { expect, it } from "vitest";
import en from "./en.json";
import hi from "./hi.json";

function keys(value: object, prefix = ""): string[] {
  return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => {
    // A null or a number in a locale file is a mistake. Only a string is a text.
    if (typeof child === "string") return [`${prefix}${key}`];
    if (typeof child === "object" && child !== null) return keys(child, `${prefix}${key}.`);
    throw new Error(`The value of ${prefix}${key} is not a text.`);
  });
}

it("has the same keys in both languages and a review note for Hindi", () => {
  expect(hi).toHaveProperty("_note", "Hindi text: needs review by a native speaker");
  expect(keys(hi).filter((key) => key !== "_note")).toEqual(keys(en));
});

it("refuses a value that is not a text", () => {
  expect(() => keys({ a: { b: null } })).toThrow("The value of a.b is not a text.");
  expect(() => keys({ a: 1 })).toThrow("The value of a is not a text.");
  expect(keys({ a: { b: "text" }, c: "text" })).toEqual(["a.b", "c"]);
});

it("tells in Hindi that a save replaces the newer draft", () => {
  for (const text of [hi.forge.readKeptOld, hi.forge.restoredOld]) {
    expect(text).toContain("आपका पाठ नए मसौदे की जगह ले लेगा");
  }
});
