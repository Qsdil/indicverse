import { describe, expect, it } from "vitest";
import { detectLanguage } from "./index";

describe("detectLanguage", () => {
  it("uses the saved language first", () => {
    localStorage.setItem("jg.lang", "en");
    expect(detectLanguage("hi-IN")).toBe("en");
  });
  it("maps hi* to hi and others to en", () => {
    expect(detectLanguage("hi-IN")).toBe("hi");
    expect(detectLanguage("fr-FR")).toBe("en");
  });
});
