import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "./i18n";
import { routes } from "./routes";

const load = vi.hoisted(() => ({ staff: new Promise<never>(() => {}) as Promise<never> }));
vi.mock("./staff/StaffRoutes", () => load.staff);

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the staff route", () => {
  it("shows a loading text, then a reload button when the file does not load", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    let fail = (_error: Error) => {};
    load.staff = new Promise<never>((_resolve, reject) => {
      fail = reject;
    });
    const router = createMemoryRouter(routes, { initialEntries: ["/staff/review"] });
    render(<RouterProvider router={router} />);
    expect(await screen.findByRole("status")).toHaveTextContent("Loading…");
    fail(new Error("The file is missing."));
    expect(await screen.findByRole("alert")).toHaveTextContent("This page did not load.");
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledOnce();
  });
});
