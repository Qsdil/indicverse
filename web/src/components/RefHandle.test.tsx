import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { RefHandle } from "./RefHandle";

it("shows the reference code and stops automatic translation of it", () => {
  render(<RefHandle code="BG 2.47" />);
  expect(screen.getByText("BG 2.47")).toHaveAttribute("translate", "no");
});
