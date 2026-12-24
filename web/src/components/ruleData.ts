import { RULE_LINES, type LineName, type RuleLine } from "../api/engine";
import type { ItemData, PassageRef } from "../api/knowledge";
import { NOT_STATED } from "../api/types";
import { readCondition, writeCondition, type ConditionDraft } from "./conditions";

export type DataLine = LineName | "note";
export type Lines = Partial<Record<DataLine, RuleLine>>;

/** The parts that only a rule has. */
export interface RuleParts {
  /** Empty: the user must select it. */
  rule_type: string;
  school: string;
  computable_id: string;
  condition_expr: ConditionDraft | null;
  exception_expr: ConditionDraft | null;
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
  }
  return { data, wrong };
}

/** Give the id of each verse that the data refers to, one time each. */
export function passageIds(data: ItemData): string[] {
  const lines = [...RULE_LINES, "note" as const].map((name) => data[name]?.passage_item_id);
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
