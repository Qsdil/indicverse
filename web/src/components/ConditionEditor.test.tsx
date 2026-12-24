import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import i18n from "../i18n";
import { ConditionEditor, ConditionText } from "./ConditionEditor";
import { readCondition, writeCondition, type Condition } from "./conditions";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

/** Show the editor and the JSON that a save sends. */
function Harness({ start }: { start: Condition | null }) {
  const [draft, setDraft] = useState(() => readCondition(start));
  const result = writeCondition(draft);
  return (
    <>
      <ConditionEditor title="Condition check" value={draft} onChange={setDraft} facts={["role"]} showErrors />
      <output>{result.ok ? JSON.stringify(result.value) : "not complete"}</output>
    </>
  );
}

const json = () => screen.getByRole("status").textContent;
const select = (name: string, text: string, box: HTMLElement = document.body) =>
  userEvent.selectOptions(within(box).getByRole("combobox", { name }), text);

describe("ConditionEditor", () => {
  it("writes valid json for a comparison", async () => {
    render(<Harness start={null} />);
    expect(json()).toBe("null");
    await userEvent.click(screen.getByRole("button", { name: "Add a check: Condition check" }));
    expect(json()).toBe("not complete");
    await userEvent.type(screen.getByRole("combobox", { name: "Name of the fact" }), "role");
    await userEvent.type(screen.getByRole("textbox", { name: "Value" }), "student");
    expect(json()).toBe('{"eq":["role","student"]}');
    await select("Kind of value", "Yes or no");
    // A value that is not selected is not "No".
    expect(json()).toBe("not complete");
    await select("Value", "No");
    expect(json()).toBe('{"eq":["role",false]}');
    await select("Check", "A fact is more than a number");
    await userEvent.type(screen.getByRole("textbox", { name: "Value" }), "7x");
    expect(json()).toBe("not complete");
    expect(screen.getByRole("textbox", { name: "Value" })).toHaveAttribute("aria-invalid", "true");
    await userEvent.clear(screen.getByRole("textbox", { name: "Value" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Value" }), "7.5");
    expect(json()).toBe('{"gt":["role",7.5]}');
    await select("Check", "A fact is stated");
    expect(json()).toBe('{"exists":"role"}');
  });

  it("writes groups, the opposite, and a list of values", async () => {
    render(<Harness start={{ eq: ["role", "student"] }} />);
    await select("Check", "All of these are true");
    expect(json()).toBe('{"all":[{"eq":["role","student"]}]}');
    await userEvent.click(screen.getByRole("button", { name: "Add a check" }));
    const second = screen.getByRole("group", { name: "Check 2" });
    await select("Check", "A fact is one of some values", second);
    await userEvent.type(within(second).getByRole("combobox", { name: "Name of the fact" }), "place");
    await userEvent.type(within(second).getByRole("textbox", { name: "Value 1" }), "home");
    await userEvent.click(within(second).getByRole("button", { name: "Add a value" }));
    await userEvent.type(within(second).getByRole("textbox", { name: "Value 2" }), "work");
    await select("Check", "The opposite of this is true", second);
    expect(json()).toBe('{"all":[{"eq":["role","student"]},{"not":{"in":["place",["home","work"]]}}]}');
    await userEvent.click(within(second).getAllByRole("button", { name: "Remove this check" }).at(-1)!);
    expect(json()).toBe('{"all":[{"eq":["role","student"]}]}');
  });

  it("gives the values back after a change of the check and a change back", async () => {
    render(<Harness start={{ in: ["place", ["home", "work"]] }} />);
    await select("Check", "A fact is equal to a value");
    expect(json()).toBe('{"eq":["place","home"]}');
    await select("Check", "A fact is more than a number");
    expect(json()).toBe("not complete");
    expect(screen.getByRole("textbox", { name: "Value" })).toHaveValue("");
    await userEvent.type(screen.getByRole("textbox", { name: "Value" }), "7");
    expect(json()).toBe('{"gt":["place",7]}');
    await userEvent.clear(screen.getByRole("textbox", { name: "Value" }));
    await select("Check", "A fact is one of some values");
    expect(json()).toBe('{"in":["place",["home","work"]]}');
  });

  it("keeps the hidden values after a change of the kind", async () => {
    render(<Harness start={{ in: ["place", ["home", "work"]] }} />);
    await select("Check", "A fact is equal to a value");
    await select("Kind of value", "Yes or no");
    await select("Value", "Yes");
    await select("Check", "A fact is one of some values");
    expect(json()).toBe('{"in":["place",[true,"work"]]}');
  });

  it("keeps each form of a stored condition", () => {
    const stored: Condition = {
      any: [
        { all: [{ lt: ["age", 12] }, { exists: "place" }] },
        { not: { in: ["place", ["home", 3, true]] } },
        { eq: ["fears_result", false] },
      ],
    };
    render(<Harness start={stored} />);
    expect(json()).toBe(JSON.stringify(stored));
  });

  it("does not offer a form that would lose checks, or that is too deep", () => {
    let deep: Condition = { exists: "a" };
    for (let depth = 1; depth < 10; depth += 1) deep = { not: deep };
    const { unmount } = render(<Harness start={deep} />);
    for (const box of screen.getAllByRole("combobox", { name: "Check" })) {
      expect(within(box).queryByRole("option", { name: "All of these are true" })?.hasAttribute("disabled") ?? true).toBe(
        box.getAttribute("data-op") !== "not",
      );
    }
    unmount();
    render(<Harness start={{ all: [{ exists: "a" }, { exists: "b" }] }} />);
    const [top] = screen.getAllByRole("combobox", { name: "Check" });
    expect(within(top).getByRole("option", { name: "A fact is stated" })).toBeDisabled();
    expect(within(top).getByRole("option", { name: "One or more of these are true" })).toBeEnabled();
  });

  it("shows a condition in words", () => {
    render(<ConditionText value={{ all: [{ eq: ["fears_result", true] }, { not: { exists: "place" } }] }} />);
    const list = screen.getAllByRole("listitem");
    expect(list[0]).toHaveTextContent("fears_result: Is equal to: Yes");
    expect(list[1]).toHaveTextContent("The opposite of this is true");
    expect(list[1]).toHaveTextContent("place: Is stated");
  });
});
