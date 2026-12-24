import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import type { ItemData } from "../api/knowledge";
import { readData, writeData } from "../components/ruleData";
import i18n from "../i18n";
import { dataStep, procedureData, textLine } from "./forge-test-data";
import { StepsEditor } from "./StepsEditor";
import { readStepErrors, type StepError } from "./stepErrors";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

/** Show the editor. The button refuses the present steps in the same way as the server. */
function show(data: ItemData, { showErrors = false, refuse }: { showErrors?: boolean; refuse?: (string | number)[] } = {}) {
  function Harness() {
    const [draft, setDraft] = useState(() => readData("rule", data));
    const [errors, setErrors] = useState<StepError[]>([]);
    const sent = writeData(draft);
    const error = new ApiError(422, "invalid_data", "x", { detail: [{ loc: refuse, msg: "x" }] });
    return (
      <>
        <StepsEditor
          value={draft.rule!.procedure!}
          onChange={(procedure) => setDraft({ ...draft, rule: { ...draft.rule!, procedure } })}
          errors={errors}
          passages={[{ item_id: "p1", ref: "BG 2.47" }]}
          facts={["is_hungry"]}
          showErrors={showErrors}
        />
        <button type="button" onClick={() => setErrors(readStepErrors(error, draft))}>
          Refuse
        </button>
        <pre data-testid="sent" data-wrong={sent.wrong}>
          {JSON.stringify(sent.data)}
        </pre>
      </>
    );
  }
  render(<Harness />);
}
const output = () => screen.getByTestId("sent");
const sent = () => JSON.parse(output().textContent) as ItemData;
const ids = () => sent().steps?.map(({ id }) => id);
const button = (name: string) => screen.getByRole("button", { name });
const step = (number: number) => screen.getByRole("group", { name: new RegExp(`^Step ${number}\\b`) });
const field = (number: number, name: string) =>
  within(within(step(number)).getByRole("group", { name })).getByRole("textbox");
const press = async (name: string, key = "{Enter}") => {
  button(name).focus();
  await userEvent.keyboard(key);
};

describe("StepsEditor", () => {
  it("sends the data again without a change", () => {
    show(procedureData());
    expect(sent()).toEqual(procedureData());
    expect(output()).toHaveAttribute("data-wrong", "false");
  });

  it("adds a step with the keyboard, and gives it the focus and a new id", async () => {
    show(procedureData({ steps: [dataStep("step-2", "Sit down.")] }));
    await press("Add a step");
    expect(field(2, "Action")).toHaveFocus();
    await userEvent.keyboard("Close your eyes.");
    expect(sent().steps).toHaveLength(2);
    expect(sent().steps![1]).toEqual(dataStep("step-3", "Close your eyes."));
  });

  it("moves a step with the keyboard, keeps the focus, and tells the new place", async () => {
    show(procedureData());
    await press("Move step 1 down");
    expect(ids()).toEqual(["wait", "check", "eat"]);
    expect(button("Move step 2 down")).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("The step is now step 2 of 3.");
    await userEvent.keyboard("{Enter}");
    expect(ids()).toEqual(["wait", "eat", "check"]);
    // The last step cannot go down, so the other button has the focus.
    expect(button("Move step 3 down")).toBeDisabled();
    expect(button("Move step 3 up")).toHaveFocus();
    expect(button("Move step 1 up")).toBeDisabled();
    await userEvent.keyboard(" ");
    expect(ids()).toEqual(["wait", "check", "eat"]);
  });

  it("asks before it removes a step with text", async () => {
    show(procedureData());
    await press("Remove step 3");
    const question = screen.getByRole("alertdialog", { name: "Step 3 has text. Remove it?" });
    expect(within(question).getByRole("button", { name: "Keep the step" })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(ids()).toEqual(["check", "wait", "eat"]);
    expect(button("Remove step 3")).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    await userEvent.click(button("Remove the step"));
    expect(ids()).toEqual(["check", "wait"]);
    expect(button("Remove step 2")).toHaveFocus();
    // A decision for the removed step needs a new step.
    expect(output()).toHaveAttribute("data-wrong", "true");
  });

  it("asks also if only a hidden part of the step has text", async () => {
    show(procedureData({ steps: [dataStep("a", "Not stated", { result: textLine("Rest.") })] }));
    await press("Remove step 1");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("removes an empty step immediately", async () => {
    show(procedureData());
    await press("Add a step");
    await press("Remove step 4");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(ids()).toEqual(["check", "wait", "eat"]);
    expect(button("Remove step 3")).toHaveFocus();
  });

  it("gives the focus to the button for a new step when no step stays", async () => {
    show(procedureData({ steps: [] }));
    expect(output()).toHaveAttribute("data-wrong", "true");
    await press("Add a step");
    await press("Remove step 1");
    expect(button("Add a step")).toHaveFocus();
  });

  it("shows the other parts of a step after a click, and names the parts that have a text", async () => {
    show(procedureData());
    expect(step(1)).toHaveTextContent("These parts have a text: Why, Decisions");
    const more = button("Other parts of step 1");
    expect(more).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(more);
    expect(more).toHaveAttribute("aria-expanded", "true");
    await userEvent.type(field(1, "What to use"), "A chair.");
    expect(field(1, "Why")).toHaveValue("A habit is not hunger.");
    expect(sent().steps![0].use).toEqual(textLine("A chair."));
  });

  it("adds a decision that goes to a different step", async () => {
    show(procedureData({ steps: [dataStep("a", "Sit."), dataStep("b", "Stand.")] }));
    await userEvent.click(button("Other parts of step 2"));
    await userEvent.click(button("Add a decision to step 2"));
    expect(output()).toHaveAttribute("data-wrong", "true");
    const decision = within(step(2)).getByRole("group", { name: "Decision 1" });
    await userEvent.type(within(decision).getByRole("combobox", { name: "Name of the fact" }), "is_tired");
    await userEvent.type(within(decision).getByRole("textbox", { name: "Value" }), "yes");
    await userEvent.selectOptions(within(decision).getByRole("combobox", { name: "Go to" }), "Step 1: Sit.");
    expect(output()).toHaveAttribute("data-wrong", "false");
    expect(sent().steps![1].next).toEqual([{ condition_expr: { eq: ["is_tired", "yes"] }, go_to: "a" }]);
    await press("Remove decision 1 of step 2");
    expect(sent().steps![1].next).toEqual([]);
    expect(button("Add a decision to step 2")).toHaveFocus();
  });

  it("changes the purpose, the materials, and the calculation of a step", async () => {
    show(procedureData({ materials: [] }));
    await userEvent.type(within(screen.getByRole("group", { name: "Purpose" })).getByRole("textbox"), " Always.");
    await userEvent.click(button("Add a material"));
    // An empty material is not sent.
    expect(sent().materials).toEqual([]);
    await userEvent.type(within(screen.getByRole("group", { name: "Material 1" })).getByRole("textbox"), "A cup.");
    await userEvent.click(button("Other parts of step 2"));
    await userEvent.type(within(step(2)).getByRole("textbox", { name: "Function of the calculation (optional)" }), "a.b@1");
    expect(sent()).toMatchObject({ purpose: textLine("Eat in moderation. Always."), materials: [textLine("A cup.")] });
    expect(sent().steps![1].computable_id).toBe("a.b@1");
  });

  it("names the step that has no action", () => {
    show(procedureData({ steps: [dataStep("a", "Sit."), dataStep("b", "Not stated")] }), { showErrors: true });
    expect(output()).toHaveAttribute("data-wrong", "true");
    expect(field(2, "Action")).toHaveAttribute("aria-invalid", "true");
    expect(field(2, "Action")).toHaveAccessibleDescription("Step 2 needs an action.");
    expect(field(1, "Action")).not.toHaveAttribute("aria-invalid", "true");
  });

  it("opens a step with a wrong hidden part, and does not close it during the correction", async () => {
    const wrong = textLine("Rest.", { label: "TEXT" });
    show(procedureData({ steps: [dataStep("a", "Sit.", { why: wrong })] }), { showErrors: true });
    const verse = within(within(step(1)).getByRole("group", { name: "Why" })).getByRole("combobox", { name: "Verse" });
    expect(verse).toHaveAttribute("aria-invalid", "true");
    await userEvent.selectOptions(verse, "BG 2.47");
    expect(verse).toBeInTheDocument();
    expect(verse).toHaveAttribute("aria-invalid", "false");
  });

  it("tells that a procedure needs a step", () => {
    show(procedureData({ steps: [] }), { showErrors: true });
    expect(button("Add a step")).toHaveAccessibleDescription("A procedure needs one or more steps.");
  });

  it.each([
    [["steps", 1, "action"], "Action"],
    [["steps", 1, "how", "text"], "How"],
  ])("shows the server error %j at its line, and keeps the text", async (refuse, name) => {
    show(procedureData(), { refuse });
    await userEvent.click(button("Refuse"));
    expect(field(2, name)).toHaveAccessibleDescription("The server did not accept this text of step 2.");
    expect(document.querySelectorAll('[aria-invalid="true"]')).toHaveLength(1);
    expect(sent()).toEqual(procedureData());
    // The error goes with its step, and it goes away after a change of the step.
    await userEvent.click(button("Move step 2 up"));
    expect(field(1, name)).toHaveAttribute("aria-invalid", "true");
    await userEvent.type(field(1, name), "x");
    expect(document.querySelector('[aria-invalid="true"]')).toBeNull();
  });

  it("shows the server error of a calculation and of a decision", async () => {
    show(procedureData(), { refuse: ["steps", 0, "next", 0, "condition_expr"] });
    await userEvent.click(button("Refuse"));
    expect(within(step(1)).getByRole("group", { name: "Decision 1" })).toHaveTextContent(
      "The server did not accept this decision of step 1.",
    );
  });

  it("shows the server error of the function of a step", async () => {
    show(procedureData(), { refuse: ["steps", 2, "computable_id"] });
    await userEvent.click(button("Refuse"));
    expect(within(step(3)).getByRole("textbox", { name: "Function of the calculation (optional)" })).toHaveAccessibleDescription(
      "The application does not know this function. Correct its name.",
    );
  });
});
