import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { I18nextProvider } from "react-i18next";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import i18n from "../i18n";
import { TopBar } from "./TopBar";

function renderBar() {
  return render(
    <MemoryRouter>
      <I18nextProvider i18n={i18n}>
        <TopBar />
      </I18nextProvider>
    </MemoryRouter>,
  );
}

describe("TopBar", () => {
  it("switches language", async () => {
    await i18n.changeLanguage("en");
    renderBar();
    await userEvent.click(screen.getByRole("button", { name: "हिन्दी" }));
    expect(document.documentElement.lang).toBe("hi");
    expect(screen.getByRole("button", { name: "हिन्दी" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "English" })).toHaveAttribute("aria-pressed", "false");
    expect(localStorage.getItem("jg.lang")).toBe("hi");
  });

  it("names the wordmark in both scripts", async () => {
    await i18n.changeLanguage("en");
    renderBar();
    expect(screen.getByText("ज्ञान ग्राफ")).toBeInTheDocument();
    expect(screen.getByText("Jnana Graph")).toBeInTheDocument();
  });

  it("has a wordmark link with an accessible name", async () => {
    await i18n.changeLanguage("en");
    renderBar();
    expect(screen.getByRole("link", { name: "ज्ञान ग्राफ Jnana Graph" })).toHaveAttribute("href", "/");
  });
});
