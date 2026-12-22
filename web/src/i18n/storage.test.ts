import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.restoreAllMocks();
  vi.resetModules();
});

describe("language storage", () => {
  it("imports when getItem throws", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const module = await import("./index");
    expect(module.default.language).toBe("en");
  });

  it("changes language when setItem throws", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const module = await import("./index");
    await module.setLanguage("hi");
    expect(module.default.language).toBe("hi");
    expect(document.documentElement.lang).toBe("hi");
  });

  it("does not save the default language", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    localStorage.clear();
    await import("./index");
    expect(setItem).not.toHaveBeenCalled();
    expect(localStorage.getItem("jg.lang")).toBeNull();
  });

  it("ignores a saved value that is not en or hi", async () => {
    localStorage.setItem("jg.lang", "fr");
    const { detectLanguage } = await import("./index");
    expect(detectLanguage("hi-IN")).toBe("hi");
    expect(detectLanguage("de")).toBe("en");
  });
});
