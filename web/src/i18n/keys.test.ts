import { expect, it } from "vitest";
import en from "./en.json";
import hi from "./hi.json";

function keys(value: object, prefix = ""): string[] {
  return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) =>
    typeof child === "object" && child !== null ? keys(child, `${prefix}${key}.`) : [`${prefix}${key}`],
  );
}

it("has the same keys in both languages and a review note for Hindi", () => {
  expect(hi).toHaveProperty("_note", "Hindi text: needs review by a native speaker");
  expect(keys(hi).filter((key) => key !== "_note")).toEqual(keys(en));
});
