import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import type { RuleResult } from "../api/engine";
import i18n from "../i18n";
import { ProcedureSteps } from "./ProcedureSteps";
import { answerStep, CAUTION, line, procedure } from "./test-data";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

const show = (result: RuleResult) =>
  render(
    <ProcedureSteps result={result} questionOf={(fact) => (fact === "is_hungry" ? "Are you hungry now?" : fact)} />,
  );
const steps = () => [...screen.getByRole("list", { name: "Steps" }).children] as HTMLElement[];
const SELECTED = "Your facts select this step";

describe("ProcedureSteps", () => {
  it("shows the caution, the purpose, and the materials before the first step", () => {
    show(procedure());
    const all = document.body.textContent;
    const places = [CAUTION, "Eat in moderation.", "Warm food.", "Ask if you are hungry."].map((text) => all.indexOf(text));
    expect(places).not.toContain(-1);
    expect(places).toEqual([...places].sort((a, b) => a - b));
    expect(screen.getByText(CAUTION)).toHaveAttribute("lang", "en");
  });

  it("shows an ordered list with the action first, and each other part below it", () => {
    show(procedure());
    expect(screen.getByRole("list", { name: "Steps" }).tagName).toBe("OL");
    expect(steps().map((step) => step.textContent.slice(0, 11))).toEqual(["Ask if you ", "Wait for so", "Eat slowly."]);
    const names = [...steps()[2].querySelectorAll("dt")].map((name) => name.textContent);
    expect(names).toEqual(["Why", "When", "Where", "How", "What to use", "Result", "Caution"]);
    expect(within(steps()[2]).getByText("Why").nextElementSibling).toHaveTextContent(/^Not stated$/);
    expect(within(steps()[2]).getByText("Caution").nextElementSibling).toHaveTextContent("Do not drink cold water.COMMENTATOR");
  });

  it("shows the label of a line, and a link to its verse", () => {
    show(procedure());
    const why = within(steps()[0]).getByText("Why").nextElementSibling as HTMLElement;
    expect(why).toHaveTextContent("TEXT");
    expect(why.querySelector(".mark svg")).not.toBeNull();
    expect(within(why).getByRole("link", { name: "Open BG 2.47" })).toHaveAttribute("href", "#passage-RULE-0009-p1");
  });

  it("gives no link to a verse that a person removed", () => {
    show(procedure({ passages: [], steps: [answerStep("a", "reference removed", { action: line("reference removed", { label: "TEXT", passage_item_id: "p1" }) })] }));
    expect(steps()[0]).toHaveTextContent(/^Reference removed/);
    expect(within(steps()[0]).queryByRole("link")).toBeNull();
  });

  it("marks the step that the facts select with an icon and a text", () => {
    show(procedure());
    const mark = within(steps()[2]).getByText(SELECTED);
    expect(mark.querySelector("svg")).not.toBeNull();
    expect(screen.getAllByText(SELECTED)).toHaveLength(1);
    expect(within(steps()[0]).getByRole("link", { name: "Next step: 3" })).toHaveAttribute("href", "#step-RULE-0009-eat");
  });

  it("shows the decisions of a step with the question of the fact", () => {
    show(procedure());
    const decisions = within(steps()[0]).getByText("Decisions").nextElementSibling as HTMLElement;
    expect(within(decisions).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Are you hungry now? Is equal to: Yes Then go to step 3.",
      "Are you hungry now? Is equal to: No Then go to step 2.",
    ]);
  });

  it("shows no mark if no next step is selected", () => {
    show(procedure({ steps: procedure().steps.map((step) => ({ ...step, next_step: null })) }));
    expect(screen.queryByText(SELECTED)).toBeNull();
    expect(screen.queryByText(/Next step/)).toBeNull();
    expect(within(steps()[0]).getByText("Decisions")).toBeInTheDocument();
  });

  it("marks only the steps on the way of the facts, also if the way goes back", () => {
    const [check, wait, eat] = procedure().steps;
    show(procedure({ steps: [{ ...check, next_step: "wait" }, { ...wait, next_step: "check" }, eat] }));
    expect(steps().map((step) => within(step).queryByText(SELECTED) !== null)).toEqual([true, true, false]);
  });

  it("does not mark a step that only follows in the list", () => {
    show(procedure({ steps: [answerStep("a", "Sit.", { next_step: "b" }), answerStep("b", "Stand.")] }));
    expect(screen.queryByText(SELECTED)).toBeNull();
    expect(screen.queryByText(/Next step/)).toBeNull();
  });

  it("shows the calculation of a step, and the reason if a value is not correct", () => {
    const computed = {
      id: "a.b", version: 1, value: "7/2", steps: ["Divide: 7 / 2 = 7/2."], unit_note: "The unit is metre.",
      step_codes: [{ code: "divide", values: { product: "7", divisor: "2", value: "7/2" } }], unit_note_code: null,
    };
    show(
      procedure({
        steps: [
          answerStep("a", "Divide.", { computed }),
          answerStep("b", "Divide again.", {
            note: "A divisor must not be zero.",
            note_code: { code: "computable_zero_divisor", values: { fields: ["b"] } },
          }),
        ],
      }),
    );
    expect(steps()[0]).toHaveTextContent("Result of the calculation: 7/2");
    expect(steps()[0]).toHaveTextContent("Divide: 7 / 2 = 7/2.");
    expect(steps()[0]).toHaveTextContent("The unit is metre.");
    expect(steps()[1]).toHaveTextContent("A divisor must not be zero.");
  });

  it("uses the Hindi names on the Hindi page", async () => {
    await i18n.changeLanguage("hi");
    show(procedure());
    expect(screen.getByRole("list", { name: "चरण" })).toHaveTextContent("आपकी जानकारी इस चरण को चुनती है");
  });

  it("shows nothing for a rule that is not a procedure", () => {
    show(procedure({ caution: null, purpose: null, materials: [], steps: [] }));
    expect(document.body).toHaveTextContent(/^$/);
  });
});
