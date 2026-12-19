import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import type { Verdict } from "../api/types";
import i18n from "../i18n";
import { VerdictLine } from "./VerdictLine";

const editions = [
  { code: "BG-GP", title: "Gita Press", year: 1923 },
  { code: "BG-X", title: "Second Edition", year: null },
];

const expected: Record<"en" | "hi", Record<Verdict, string>> = {
  en: {
    found: "Found in Gita Press",
    close_match: "Close match in Gita Press",
    not_found: "Not found in editions searched",
  },
  hi: {
    found: "Gita Press में मिला",
    close_match: "Gita Press में मिलता-जुलता पाठ",
    not_found: "खोजे गए संस्करणों में नहीं मिला",
  },
};

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("VerdictLine", () => {
  for (const lang of ["en", "hi"] as const) {
    for (const verdict of ["found", "close_match", "not_found"] as const) {
      it(`never shows the word fake (${lang}, ${verdict})`, async () => {
        await i18n.changeLanguage(lang);
        const { container } = render(
          <VerdictLine verdict={verdict} edition="Gita Press" editionsSearched={editions} />,
        );
        expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(expected[lang][verdict]);
        expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
        expect(container.textContent).not.toMatch(/fake|फर्जी|फ़र्ज़ी|नकली/i);
      });
    }
  }

  it("lists the editions and a missing year only for not_found", () => {
    const { rerender } = render(<VerdictLine verdict="not_found" editionsSearched={editions} />);
    expect(
      screen.getByText("We did not find these words in the editions that we searched."),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Gita Press (year: 1923)",
      "Second Edition (year: Not stated)",
    ]);
    rerender(<VerdictLine verdict="found" edition="Gita Press" editionsSearched={editions} />);
    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
  });
});
