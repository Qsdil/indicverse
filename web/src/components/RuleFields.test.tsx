import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import { RULE_LINES } from "../api/engine";
import i18n from "../i18n";
import { RuleFields } from "./RuleFields";
import { readData, writeData, type DataDraft } from "./ruleData";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

function Harness() {
  const [draft, setDraft] = useState<DataDraft>(() => readData("claim", {}));
  const { data, wrong } = writeData(draft);
  return (
    <>
      <RuleFields
        lines={draft.lines}
        passages={[{ item_id: "p1", ref: "BG 2.47" }]}
        showErrors
        onChange={(lines) => setDraft({ ...draft, lines })}
      />
      <output data-wrong={wrong}>{JSON.stringify(data)}</output>
    </>
  );
}
const output = () => screen.getByRole("status");
const sent = () => JSON.parse(output().textContent) as Record<string, unknown>;

describe("RuleFields", () => {
  it("shows the 12 lines, each with a label and a verse", () => {
    render(<Harness />);
    const lines = screen.getAllByRole("group");
    expect(lines).toHaveLength(RULE_LINES.length);
    for (const line of lines) {
      expect(within(line).getByRole("textbox")).toHaveAttribute("placeholder", "Not stated");
      expect(within(line).getByRole("combobox", { name: "Label" })).toHaveValue("INFERENCE");
      expect(within(line).getByRole("combobox", { name: "Verse" })).toHaveValue("");
    }
    // A line with no text has no label.
    expect(document.querySelector(".mark")).toBeNull();
    expect(sent().do).toEqual({ text: "Not stated", label: "INFERENCE", passage_item_id: null });
  });

  it("text label needs a passage", async () => {
    render(<Harness />);
    const line = screen.getByRole("group", { name: "What the source says" });
    await userEvent.type(within(line).getByRole("textbox"), "Act now.");
    await userEvent.selectOptions(within(line).getByRole("combobox", { name: "Label" }), "TEXT");
    expect(output()).toHaveAttribute("data-wrong", "true");
    const verse = within(line).getByRole("combobox", { name: "Verse" });
    expect(verse).toHaveAttribute("aria-invalid", "true");
    expect(verse).toHaveAccessibleDescription("A line with the label TEXT needs its verse.");
    await userEvent.selectOptions(verse, "BG 2.47");
    expect(output()).toHaveAttribute("data-wrong", "false");
    expect(sent().what).toEqual({ text: "Act now.", label: "TEXT", passage_item_id: "p1" });
    expect(line.querySelector(".mark svg")).not.toBeNull();
    await userEvent.clear(within(line).getByRole("textbox"));
    expect(sent().what).toEqual({ text: "Not stated", label: "INFERENCE", passage_item_id: null });
  });
});
