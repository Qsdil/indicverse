import { RULE_LINES, STEP_LINES, type LineName, type RuleLine, type StepLineName } from "../api/engine";
import type { DataStep, ItemData, PassageRef } from "../api/knowledge";
import { NOT_STATED } from "../api/types";
import { readCondition, writeCondition, type ConditionDraft } from "./conditions";

export type DataLine = LineName | "note";
export type Lines = Partial<Record<DataLine, RuleLine>>;

/** A decision after a step: if the condition is true, the reader goes to a step. */
export interface BranchDraft {
  condition: ConditionDraft | null;
  /** The id of a step. Empty: the user must select it. */
  go_to: string;
}

export interface StepDraft {
  id: string;
  lines: Record<StepLineName, RuleLine>;
  computable_id: string;
  next: BranchDraft[];
}

export interface ProcedureDraft {
  purpose: RuleLine;
  materials: RuleLine[];
  steps: StepDraft[];
}

/** The parts that only a rule has. */
export interface RuleParts {
  /** Empty: the user must select it. */
  rule_type: string;
  school: string;
  computable_id: string;
  condition_expr: ConditionDraft | null;
  exception_expr: ConditionDraft | null;
  /** Only a procedure has it. A text that the tab kept from before can miss it. */
  procedure?: ProcedureDraft;
}

/** The data of an item while the user edits it. A text that is not stated is empty here. */
export interface DataDraft {
  /** The data of the server. It keeps the parts that the page does not edit. */
  base: ItemData;
  lines: Lines;
  groups: string[][] | null;
  rule: RuleParts | null;
}

export const EMPTY_LINE: RuleLine = { text: "", label: "INFERENCE", passage_item_id: null };

export const EMPTY_PROCEDURE: ProcedureDraft = { purpose: EMPTY_LINE, materials: [], steps: [] };

const asEntry = (text: string | undefined) => (text === undefined || text === NOT_STATED ? "" : text);
export const readLine = (line: RuleLine | undefined): RuleLine => ({
  ...EMPTY_LINE,
  ...line,
  text: asEntry(line?.text),
});

/** Give the line for the server. A line with no text says "Not stated", and it has no source. */
export function writeLine(line: RuleLine): RuleLine {
  const text = line.text.trim();
  return text ? { ...line, text } : { ...EMPTY_LINE, text: NOT_STATED };
}

/** A line with the label TEXT comes from a verse, so it must name the verse. */
export function needsPassage(line: RuleLine): boolean {
  return line.text.trim() !== "" && line.label === "TEXT" && line.passage_item_id === null;
}

export function linesOf(type: string): readonly DataLine[] {
  return type === "rule" || type === "claim" ? RULE_LINES : ["note"];
}

function stepLines(give: (name: StepLineName) => RuleLine) {
  return Object.fromEntries(STEP_LINES.map((name) => [name, give(name)])) as Record<StepLineName, RuleLine>;
}

export const emptyStep = (id: string): StepDraft => ({
  id,
  lines: stepLines(() => EMPTY_LINE),
  computable_id: "",
  next: [],
});

export const isProcedure = ({ rule_type }: { rule_type?: string }) => rule_type === "PROCEDURE";

export function readProcedure(data: ItemData): ProcedureDraft {
  return {
    purpose: readLine(data.purpose),
    materials: (data.materials ?? []).map(readLine),
    steps: (data.steps ?? []).map((step) => ({
      id: step.id,
      lines: stepLines((name) => readLine(step[name])),
      computable_id: step.computable_id ?? "",
      next: step.next.map(({ condition_expr, go_to }) => ({ condition: readCondition(condition_expr), go_to })),
    })),
  };
}

export const needsAction = ({ lines }: StepDraft) => lines.action.text.trim() === "";
export const needsTarget = ({ go_to }: BranchDraft, steps: StepDraft[]) => !steps.some(({ id }) => id === go_to);

/** Tell if a part of the decision is not complete. */
export const isOpenBranch = (branch: BranchDraft, steps: StepDraft[]) =>
  branch.condition === null || !writeCondition(branch.condition).ok || needsTarget(branch, steps);

function writeProcedure({ purpose, materials, steps }: ProcedureDraft): { data: ItemData; wrong: boolean } {
  const written = steps.map(
    ({ id, lines, computable_id, next }): DataStep => ({
      id,
      ...stepLines((name) => writeLine(lines[name])),
      computable_id: computable_id.trim() || null,
      next: next.flatMap(({ condition, go_to }) => {
        const expr = writeCondition(condition);
        return expr.ok && expr.value ? [{ condition_expr: expr.value, go_to }] : [];
      }),
    }),
  );
  return {
    data: {
      purpose: writeLine(purpose),
      materials: materials.filter(({ text }) => text.trim()).map(writeLine),
      steps: written,
    },
    wrong:
      steps.length === 0 ||
      [purpose, ...materials, ...steps.flatMap(({ lines }) => Object.values(lines))].some(needsPassage) ||
      steps.some((step) => needsAction(step) || step.next.some((branch) => isOpenBranch(branch, steps))),
  };
}

export function readData(type: string, data: ItemData): DataDraft {
  return {
    base: data,
    lines: Object.fromEntries(linesOf(type).map((name) => [name, readLine(data[name])])),
    groups: type === "rule" || type === "claim" ? (data.evidence_groups ?? []) : null,
    rule:
      type === "rule"
        ? {
            rule_type: data.rule_type ?? "",
            school: asEntry(data.school),
            computable_id: data.computable_id ?? "",
            condition_expr: readCondition(data.condition_expr),
            exception_expr: readCondition(data.exception_expr),
            ...(isProcedure(data) ? { procedure: readProcedure(data) } : {}),
          }
        : null,
  };
}

export const needsType = (rule: RuleParts) => rule.rule_type === "";
export const needsFunction = (rule: RuleParts) =>
  rule.rule_type === "COMPUTABLE" && rule.computable_id.trim() === "";

/** Give the data for the server. `wrong` is true if the user must correct a field first. */
export function writeData(draft: DataDraft): { data: ItemData; wrong: boolean } {
  const lines = Object.entries(draft.lines) as [DataLine, RuleLine][];
  let wrong = lines.some(([, line]) => needsPassage(line));
  const data: ItemData = {
    ...draft.base,
    ...Object.fromEntries(lines.map(([name, line]) => [name, writeLine(line)])),
  };
  // A group with no verse supports nothing, and the server refuses it.
  if (draft.groups) data.evidence_groups = draft.groups.filter((group) => group.length > 0);
  if (draft.rule) {
    const condition = writeCondition(draft.rule.condition_expr);
    const exception = writeCondition(draft.rule.exception_expr);
    wrong ||= needsType(draft.rule) || needsFunction(draft.rule) || !condition.ok || !exception.ok;
    data.rule_type = draft.rule.rule_type;
    data.school = draft.rule.school.trim() || NOT_STATED;
    data.computable_id = draft.rule.computable_id.trim() || null;
    data.condition_expr = condition.ok ? condition.value : null;
    data.exception_expr = exception.ok ? exception.value : null;
    // The server refuses the parts of a procedure in a rule of a different type.
    delete data.purpose;
    delete data.materials;
    delete data.steps;
    if (isProcedure(draft.rule)) {
      const procedure = writeProcedure(draft.rule.procedure ?? EMPTY_PROCEDURE);
      Object.assign(data, procedure.data);
      wrong ||= procedure.wrong;
    }
  }
  return { data, wrong };
}

/** Give the id of each verse that the data refers to, one time each. */
export function passageIds(data: ItemData): string[] {
  const { purpose, materials = [], steps = [] } = data;
  const lines = [
    ...[...RULE_LINES, "note" as const].map((name) => data[name]),
    purpose,
    ...materials,
    ...steps.flatMap((step) => STEP_LINES.map((name) => step[name])),
  ].map((line) => line?.passage_item_id);
  const all = [...lines, ...(data.evidence_groups ?? []).flat()];
  return [...new Set(all.filter((id) => typeof id === "string"))];
}

export function refOf(passages: PassageRef[], id: string): string {
  return passages.find(({ item_id }) => item_id === id)?.ref ?? id;
}

/** Give the names of the facts of a rule, for the suggestions of the condition editor. */
export function factNames(data: ItemData): string[] {
  return (data.needed_facts ?? []).map((fact) => (typeof fact === "string" ? fact : fact.name));
}
