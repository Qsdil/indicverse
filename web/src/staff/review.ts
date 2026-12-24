import type { ItemData, PassageRef } from "../api/knowledge";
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

interface CommentaryText {
  ref: string | null;
  commentator: string;
  school: string;
  language: string;
  text: string;
  /** The verse of the commentary. It is null when the verse does not exist. */
  passage: TranslationText["passage"];
}

interface PageText {
  ref: null;
  text: string;
  origin: string;
  page_id: string;
  page_number: number;
  file_name: string;
}

/** The text of a knowledge item. Its `ref` is its code. The other texts are null before the judgement. */
interface NodeText {
  ref: string;
  type: string;
  label: string | null;
  text: string | null;
  data: ItemData | null;
}

/**
 * The text of a link: the code of the first item, the type, and the code of the second item. Only
 * the id of the verse is not null before the judgement.
 */
interface LinkText {
  ref: null;
  type: string | null;
  text: string | null;
  weight: number | null;
  evidence_passage_id: string | null;
  origin_source: string | null;
  origin_version: string | null;
}

export const ITEM_TYPES = ["passage", "translation", "commentary", "page_text", "node", "link"] as const;
export type ItemType = (typeof ITEM_TYPES)[number];

/** The JSON of GET /api/v1/review/counts: the number of items for each status and type. */
export type ReviewCounts = Record<string, Partial<Record<ItemType, number>> | undefined>;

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
  /** The codes of the parser issues of an imported verse. */
  issues: string[];
  approvals: {
    approver_id: string;
    role: string;
    decision: string;
    note: string | null;
    at: string;
  }[];
  /** The user must read the verses and judge them first (R5). Before this, the text is null. */
  judgement_needed: boolean;
  /** The item that takes the judgement. For an older draft, it is a different item. */
  judgement_item_id: string | null;
  judgements: { approver_id: string; role: string; text: string; at: string }[];
  /** The verses that support a knowledge item or a link. */
  sources: (PassageRef & { text_dev: string; iast: string; status: string })[];
  /** A knowledge item or a link with a high risk has no source verse. */
  no_source: boolean;
} & (
  | { item_type: "passage"; text: PassageText }
  | { item_type: "translation"; text: TranslationText }
  | { item_type: "commentary"; text: CommentaryText }
  | { item_type: "page_text"; text: PageText }
  | { item_type: "node"; text: NodeText }
  | { item_type: "link"; text: LinkText }
);

export const STATE_ICONS: Record<string, "ok" | "pending" | "closed"> = {
  open: "pending",
  draft: "pending",
  approved: "ok",
  released: "ok",
  rejected: "closed",
  replaced: "closed",
  stale: "pending",
  suspended: "closed",
  purged: "closed",
  deleted: "closed",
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

/**
 * Tell if the page must hide the text of an item with a high risk (R5). The server hides the text
 * of an item with a source verse. It has no judgement for an item with no source verse, but the
 * judgement still comes first (Ruling K83): the server keeps it as a detail of the reviewer.
 */
export function needsJudgement(me: Me, item: ReviewItem): boolean {
  return (
    item.judgement_needed ||
    (item.no_source &&
      permission(me, item).allowed.length > 0 &&
      ![...item.approvals, ...item.judgements].some(({ approver_id }) => approver_id === me.id))
  );
}

/** The key of the text that the user sees. A new version of the verse is a new text. */
export function textKey(item: ReviewItem, hidden = false): string {
  const verse =
    item.item_type === "translation" || item.item_type === "commentary"
      ? item.text.passage?.version
      : item.version;
  return `${item.id}:${verse ?? "none"}${hidden ? ":hidden" : ""}`;
}
