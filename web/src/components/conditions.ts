import type { FactKind, FactValue } from "../api/engine";
import type { Condition } from "../api/knowledge";
import { entryOf, readNumber } from "./factEntry";

export type { Condition };

// The same number as MAX_DEPTH in backend/app/modules/engine/conditions.py.
export const MAX_DEPTH = 10;
// The same number as MAX_IN_ITEMS.
export const MAX_VALUES = 200;

export const GROUP_OPS = ["all", "any", "not"] as const;
export const LEAF_OPS = ["eq", "in", "lt", "gt", "exists"] as const;
export type GroupOp = (typeof GROUP_OPS)[number];
export type LeafOp = (typeof LEAF_OPS)[number];

/** A value as the user types it. */
export interface ValueDraft {
  kind: FactKind;
  entry: string;
}

export interface GroupDraft {
  op: GroupOp;
  /** "not" has one item. */
  items: ConditionDraft[];
}

export interface LeafDraft {
  op: LeafOp;
  fact: string;
  /** A check uses only some of them (`usedValues`). The others stay for a change back. */
  values: ValueDraft[];
}

/** A condition while the user edits it. It can have parts that are not complete. */
export type ConditionDraft = GroupDraft | LeafDraft;

export const isGroup = (draft: ConditionDraft): draft is GroupDraft => "items" in draft;

/** Give the values that the check uses. Only "in" can have more than one value. */
export const usedValues = ({ op, values }: LeafDraft): ValueDraft[] =>
  op === "in" ? values : op === "exists" ? [] : values.slice(0, 1);

export const emptyValue = (kind: FactKind): ValueDraft => ({ kind, entry: "" });
export const emptyCheck = (): LeafDraft => ({ op: "eq", fact: "", values: [emptyValue("text")] });

function kindOf(value: FactValue): FactKind {
  if (typeof value === "boolean") return "bool";
  return typeof value === "number" ? "number" : "text";
}

const readValue = (value: FactValue): ValueDraft => ({ kind: kindOf(value), entry: entryOf(value) });

function read(condition: Condition): ConditionDraft {
  if ("all" in condition) return { op: "all", items: condition.all.map(read) };
  if ("any" in condition) return { op: "any", items: condition.any.map(read) };
  if ("not" in condition) return { op: "not", items: [read(condition.not)] };
  if ("exists" in condition) {
    return { op: "exists", fact: condition.exists, values: [emptyValue("text")] };
  }
  if ("in" in condition) {
    return { op: "in", fact: condition.in[0], values: condition.in[1].map(readValue) };
  }
  if ("eq" in condition) return { op: "eq", fact: condition.eq[0], values: [readValue(condition.eq[1])] };
  const [op, [fact, value]] = "lt" in condition ? (["lt", condition.lt] as const) : (["gt", condition.gt] as const);
  return { op, fact, values: [readValue(value)] };
}

export function readCondition(condition: Condition | null | undefined): ConditionDraft | null {
  return condition ? read(condition) : null;
}

/** Give the value of an entry, or undefined for an entry that is empty or not correct. */
export function writeValue({ kind, entry }: ValueDraft): FactValue | undefined {
  const text = entry.trim();
  if (text === "") return undefined;
  if (kind === "bool") return text === "yes" ? true : text === "no" ? false : undefined;
  return kind === "number" ? (readNumber(text) ?? undefined) : text;
}

function write(draft: ConditionDraft): Condition | undefined {
  if (isGroup(draft)) {
    const items = draft.items.map(write).filter((item) => item !== undefined);
    if (items.length === 0 || items.length < draft.items.length) return undefined;
    if (draft.op === "not") return { not: items[0] };
    return draft.op === "all" ? { all: items } : { any: items };
  }
  const fact = draft.fact.trim();
  if (!fact) return undefined;
  if (draft.op === "exists") return { exists: fact };
  const used = usedValues(draft);
  const values = used.map(writeValue).filter((value) => value !== undefined);
  if (values.length === 0 || values.length < used.length) return undefined;
  if (draft.op === "in") return { in: [fact, values] };
  const [value] = values;
  if (draft.op === "eq") return { eq: [fact, value] };
  if (typeof value !== "number") return undefined;
  return draft.op === "lt" ? { lt: [fact, value] } : { gt: [fact, value] };
}

type Written = { ok: true; value: Condition | null } | { ok: false };

/** Give the JSON of a condition. A condition with a part that is not complete has no JSON. */
export function writeCondition(draft: ConditionDraft | null): Written {
  if (draft === null) return { ok: true, value: null };
  const value = write(draft);
  return value ? { ok: true, value } : { ok: false };
}

export function height(draft: ConditionDraft): number {
  return isGroup(draft) ? 1 + Math.max(0, ...draft.items.map(height)) : 1;
}

/** Give the one check inside a group, or null if a change to a check would lose other checks. */
export function onlyLeaf(draft: ConditionDraft): LeafDraft | null {
  if (!isGroup(draft)) return draft;
  return draft.items.length === 1 ? onlyLeaf(draft.items[0]) : null;
}

/** Change the operator, and keep each part of the condition. */
export function changeOp(draft: ConditionDraft, op: GroupOp | LeafOp): ConditionDraft {
  if (op === "all" || op === "any" || op === "not") {
    // A group with one item can become each other group. "not" around some items needs a new level.
    if (isGroup(draft) && (op !== "not" || draft.items.length === 1)) return { ...draft, op };
    return { op, items: [draft] };
  }
  const leaf = onlyLeaf(draft);
  if (!leaf) return draft;
  // An empty value has no text of the user, for example the empty number that hides the other values.
  const kept = leaf.values.filter(({ entry }) => entry.trim() !== "");
  const values = kept.length > 0 ? kept : leaf.values.slice(0, 1);
  const needsNumber = (op === "lt" || op === "gt") && values[0].kind !== "number";
  return { op, fact: leaf.fact, values: needsNumber ? [emptyValue("number"), ...kept] : values };
}
