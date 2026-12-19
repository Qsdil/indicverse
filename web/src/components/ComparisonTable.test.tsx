import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import i18n from "../i18n";
import { ComparisonTable } from "./ComparisonTable";

const rows = [
  {
    pada_index: 0,
    stored: [
      { text: "कर्मण्येवाधिकारस्ते", same: true },
      { text: "मा", same: false },
    ],
    user: [
      { text: "कर्मण्येवाधिकारस्ते", same: true },
      { text: "सदा", same: false },
      { text: "एव", same: false },
    ],
  },
  { pada_index: 1, stored: [{ text: "फलेषु", same: true }], user: [] },
];

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("ComparisonTable", () => {
  it("marks different tokens", () => {
    const { container } = render(<ComparisonTable rows={rows} editionTitle="Gita Press" inputScript="devanagari" />);
    const marks = [...container.querySelectorAll("mark.diff")].map((mark) => mark.firstChild);
    expect(marks.map((word) => word?.textContent)).toEqual(["सदा", "एव", "मा"]);
  });

  it("shows one row for each pada under the two headers", () => {
    render(<ComparisonTable rows={rows} editionTitle="Gita Press" inputScript="devanagari" />);
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Your quote",
      "Stored verse (Gita Press)",
    ]);
    const first = within(screen.getAllByRole("row")[1]).getAllByRole("cell");
    expect(first.map((cell) => cell.textContent)).toEqual([
      "कर्मण्येवाधिकारस्ते सदा (different) एव (different)",
      "कर्मण्येवाधिकारस्ते मा (different)",
    ]);
    expect(screen.getAllByRole("row")).toHaveLength(3);
  });

  it("keeps the stored line when the user cell is empty", () => {
    render(<ComparisonTable rows={rows} editionTitle="Gita Press" inputScript="devanagari" />);
    const cells = within(screen.getAllByRole("row")[2]).getAllByRole("cell");
    expect(cells[0]).toBeEmptyDOMElement();
    expect(cells[1]).toHaveTextContent("फलेषु");
    expect(cells[1]).toHaveAttribute("lang", "sa");
  });

  it("tells a screen reader about each mark in the page language", async () => {
    await i18n.changeLanguage("hi");
    const { container } = render(
      <ComparisonTable rows={rows} editionTitle="Gita Press" inputScript="devanagari" />,
    );
    const notes = [...container.querySelectorAll("mark.diff > .visually-hidden")];
    expect(notes).toHaveLength(3);
    for (const note of notes) {
      expect(note).toHaveTextContent("(अलग)");
      expect(note).toHaveAttribute("lang", "hi");
    }
  });

  it.each([
    ["devanagari", "sa"],
    ["iast", "sa-Latn"],
    ["latin", "sa-Latn"],
  ] as const)("gives the user cell a language for %s input", (inputScript, lang) => {
    render(<ComparisonTable rows={rows} editionTitle="Gita Press" inputScript={inputScript} />);
    expect(screen.getAllByRole("cell")[0]).toHaveAttribute("lang", lang);
  });

  it("explains the mark only when a word is different", () => {
    const { rerender } = render(<ComparisonTable rows={rows} editionTitle="Gita Press" inputScript="devanagari" />);
    expect(screen.getByText("A dotted underline shows a different word.")).toBeInTheDocument();
    rerender(<ComparisonTable rows={[rows[1]]} editionTitle="Gita Press" inputScript="devanagari" />);
    expect(screen.queryByText("A dotted underline shows a different word.")).not.toBeInTheDocument();
  });
});
