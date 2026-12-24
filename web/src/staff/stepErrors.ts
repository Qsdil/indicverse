import { ApiError } from "../api/client";
import type { DataDraft, StepDraft } from "../components/ruleData";

/** A part of a step that the server refused. */
export interface StepError {
  /** The refused step. After a change, the page has a new object, so the error goes away. */
  step: StepDraft;
  /** The name of a line, "computable_id", or "next". */
  field: string;
  /** The place of the decision in `next`. */
  branch: number | null;
}

/** Give the steps that an error of the server names, for example `["steps", 1, "action"]`. */
export function readStepErrors(error: unknown, draft: DataDraft): StepError[] {
  const body = error instanceof ApiError ? (error.body as { detail?: unknown } | null) : null;
  if (!Array.isArray(body?.detail)) return [];
  return (body.detail as { loc?: unknown }[]).flatMap(({ loc }) => {
    if (!Array.isArray(loc) || loc[0] !== "steps") return [];
    const [, place, field, branch] = loc as unknown[];
    const step = typeof place === "number" ? draft.rule?.procedure?.steps[place] : undefined;
    if (!step) return [];
    return [{ step, field: String(field), branch: typeof branch === "number" ? branch : null }];
  });
}
