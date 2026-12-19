import { afterEach, expect, it, vi } from "vitest";
import { readSaved, save } from "./storage";

afterEach(() => vi.restoreAllMocks());

it("gives a saved value, and null for a value that is not there", () => {
  save("jg.test", "one");
  expect(readSaved("jg.test")).toBe("one");
  expect(readSaved("jg.other")).toBeNull();
});

it("gives null and does not fail when the browser blocks the storage", () => {
  const blocked = () => {
    throw new Error("blocked");
  };
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
  expect(() => save("jg.test", "one")).not.toThrow();
  expect(readSaved("jg.test")).toBeNull();
});
