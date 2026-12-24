import { describe, expect, it } from "vitest";
import { safeStaffPath } from "./session";

describe("safeStaffPath", () => {
  it.each(["/staff", "/staff/review", "/staff/review?state=open#top", "/ask", "/my-rules", "/forge", "/forge/00000000-0000-4000-8000-000000000001"])("keeps %s", (path) => {
    expect(safeStaffPath(path)).toBe(path);
  });

  it.each([
    undefined,
    7,
    "",
    "/",
    "/staffing",
    "/asking",
    "/ask/../",
    "/forge/../staff",
    "/forge//evil.example",
    "staff/review",
    "//evil.example/staff",
    "https://evil.example/staff",
    "/staff/..//evil.example",
    "/staff/%2e%2e/",
    "/staff\\..\\..\\evil.example",
    "/staff/..\\\\evil.example",
    "\\\\evil.example/staff",
    "/staff/login",
    "/staff/totp",
  ])("replaces %s with the staff start page", (path) => {
    expect(safeStaffPath(path)).toBe("/staff");
  });
});
