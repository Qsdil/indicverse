import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Nameboard } from "./Nameboard";

const board = {
  dev: "भगवद्गीता २.४७",
  iast: "Bhagavad Gītā 2.47",
  en: "Bhagavad Gita 2.47",
  hi: "श्रीमद्भगवद्गीता २.४७",
};

describe("Nameboard", () => {
  it("shows three scripts", () => {
    render(<Nameboard board={board} lang="en" variant="filled" />);
    expect(screen.getByText(board.dev)).toHaveAttribute("lang", "sa");
    expect(screen.getByText(board.iast)).toHaveAttribute("lang", "sa-Latn");
    expect(screen.getByText(board.en)).toHaveAttribute("lang", "en");
    expect(screen.queryByText(board.hi)).not.toBeInTheDocument();
  });

  it("shows Hindi third line when lang is hi", () => {
    render(<Nameboard board={board} lang="hi" variant="outline" />);
    expect(screen.getByText(board.hi)).toHaveAttribute("lang", "hi");
    expect(screen.queryByText(board.en)).not.toBeInTheDocument();
  });
});
