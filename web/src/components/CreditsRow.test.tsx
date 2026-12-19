import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import i18n from "../i18n";
import { CreditsRow } from "./CreditsRow";

const credits = { edition: "Gita Press", translator: "Not stated", approver: "A. Reviewer", version: 3 };

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("CreditsRow", () => {
  it("shows the four items with middle dots", () => {
    const { container } = render(<CreditsRow credits={credits} />);
    expect(container).toHaveTextContent(
      "Edition: Gita Press · Translator: Not stated · Approved by: A. Reviewer · Version 3",
    );
  });

  it("translates a missing value in the Hindi UI", async () => {
    await i18n.changeLanguage("hi");
    const { container } = render(<CreditsRow credits={credits} />);
    expect(container).toHaveTextContent("अनुवादक: उल्लेख नहीं");
  });
});
