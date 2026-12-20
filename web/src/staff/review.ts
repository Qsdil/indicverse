import { hasRole, type Me } from "./session";

export const DECISIONS = ["approve", "reject", "add_detail", "ask_expert"] as const;
export type Decision = (typeof DECISIONS)[number];

interface PassageText {
  ref: string;
  padas: string[];
  iast: string;
}

interface TranslationText {
  ref: string | null;
  language: string;
  translator: string;
  text: string;
  /** The verse of the translation. It is null when the verse does not exist. */
  passage: {
    text_dev: string;
    iast: string;
    version: number;
    status: string;
    edition_code: string;
  } | null;
}

/** The JSON of one item of GET /api/v1/review. */
export type ReviewItem = {
  id: string;
  item_id: string;
  version: number;
  area: string;
  risk: string;
  required_approvals: number;
  status: string;
  author_id: string;
  created_at: string;
  approvals: {
    approver_id: string;
    role: string;
    decision: string;
    note: string | null;
    at: string;
  }[];
} & ({ item_type: "passage"; text: PassageText } | { item_type: "translation"; text: TranslationText });

export const STATE_ICONS: Record<string, "ok" | "pending" | "closed"> = {
  open: "pending",
  draft: "pending",
  approved: "ok",
  released: "ok",
  rejected: "closed",
  replaced: "closed",
};

interface Permission {
  allowed: readonly Decision[];
  /** The i18n key that tells why a decision is not possible. */
  why: string | null;
}

/** Give the decisions that the server accepts from this user (backend review/service.py). */
export function permission(me: Me, item: ReviewItem): Permission {
  if (item.status !== "open") return { allowed: [], why: "staff.review.closed" };
  if (item.author_id === me.id) return { allowed: [], why: "staff.review.author" };
  const inArea = me.roles.some(
    ({ role, area }) => (role === "reviewer" || role === "expert") && area === item.area,
  );
  if (!inArea && !hasRole(me, ["superadmin"])) return { allowed: [], why: "staff.review.role" };
  const decided = item.approvals.some(
    ({ approver_id, decision }) =>
      approver_id === me.id && (decision === "approve" || decision === "reject"),
  );
  return decided
    ? { allowed: ["add_detail", "ask_expert"], why: "staff.review.decided" }
    : { allowed: DECISIONS, why: null };
}

/** The key of the text that the user sees. A new version of the verse is a new text. */
export function textKey(item: ReviewItem): string {
  const verse = item.item_type === "passage" ? item.version : item.text.passage?.version;
  return `${item.id}:${verse ?? "none"}`;
}
