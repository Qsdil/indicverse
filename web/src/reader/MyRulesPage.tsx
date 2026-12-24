import { useRef } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { ApiError } from "../api/client";
import type { NodeStatus } from "../api/engine";
import type { ForgeDraft } from "../api/forge";
import type { KnowledgeItem } from "../api/knowledge";
import { LabelMark, Mark, type IconName } from "../components/LabelMark";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { ruleHandle, useRuleText } from "../components/ruleText";
import { NOT_STATED } from "../api/types";
import { DRAFTS, FORGE_ERRORS } from "../staff/forge";
import { ModelNotice } from "../staff/ForgeParts";
import type { ForgeState } from "../staff/ForgePage";
import { useAction, useKnowledge } from "../staff/hooks";
import { ConfirmButton, ErrorText } from "../staff/PageParts";
import { PageTitle } from "../staff/PageTitle";
import { useStaffRequest } from "../staff/session";
import { LoadError } from "../staff/StaffParts";

const ICONS: Record<NodeStatus, { icon: IconName; tone?: "approved" | "pending" }> = {
  draft: { icon: "clock", tone: "pending" },
  approved: { icon: "check", tone: "approved" },
  released: { icon: "check", tone: "approved" },
  stale: { icon: "clock", tone: "pending" },
  rejected: { icon: "cross" },
  replaced: { icon: "arrow" },
  suspended: { icon: "cross" },
  purged: { icon: "cross" },
};

// The limit of StartBody in backend/app/modules/forge/routes.py.
const MAX_VERSES = 20;

/**
 * The owner cannot change a stored rule (Ruling K62). The owner can stop it, and start a new draft
 * with the same text.
 */
function RuleActions({ rule, onChange }: { rule: KnowledgeItem; onChange: () => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const navigate = useNavigate();
  const action = useAction(FORGE_ERRORS);
  const all = [...new Set(((rule.data ?? {}).evidence_groups ?? []).flat())];
  const verses = all.slice(0, MAX_VERSES);
  // A second try uses the draft of the first try.
  const made = useRef<ForgeDraft | null>(null);

  function copy() {
    void action.run(async () => {
      const start = { passage_item_ids: verses, area: rule.area, label: rule.label };
      made.current ??= await request<ForgeDraft>(DRAFTS, { method: "POST", body: JSON.stringify(start) });
      const { id, revision } = made.current;
      let state: ForgeState | null = null;
      try {
        const body = JSON.stringify({ rule: rule.data, revision });
        await request<ForgeDraft>(`${DRAFTS}/${id}`, { method: "PUT", body });
      } catch (error) {
        // The draft is there, but it does not have the text of the rule.
        if (error instanceof ApiError && error.status === 401) throw error;
        if (!(error instanceof ApiError) || error.status >= 500) {
          action.setError("myRules.notCopiedYet");
          return;
        }
        // A different revision: an earlier try saved the text, but its answer did not arrive.
        if (error.code !== "stale_version") state = { done: "forge.notCopied" };
      }
      void navigate(`/forge/${id}`, { state });
    });
  }

  return (
    <div className="mark-row">
      {rule.status === "suspended" || rule.status === "purged" ? null : (
        <ConfirmButton
          label={t("myRules.stop", { rule: rule.label })}
          question={t("myRules.stopQuestion")}
          confirmLabel={t("myRules.stopIt")}
          onConfirm={async () => {
            await request(`/api/v1/knowledge/${encodeURIComponent(rule.code)}/stop`, { method: "POST" });
            onChange();
          }}
        />
      )}
      {all.length > MAX_VERSES ? <p>{t("myRules.lostVerses", { number: all.length - MAX_VERSES })}</p> : null}
      {verses.length > 0 ? (
        <button type="button" className="button-secondary" aria-busy={action.busy} onClick={copy}>
          {t("myRules.copy", { rule: rule.label })}
        </button>
      ) : null}
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </div>
  );
}

function PersonalRule({ rule, onChange }: { rule: KnowledgeItem; onChange: () => void }) {
  const { t } = useTranslation();
  const show = useRuleText();
  return (
    <li>
      <section>
      <h2 tabIndex={-1}>{rule.label}</h2>
      <p className="mark-row">
        <RefHandle code={ruleHandle(rule)} />
        <Mark {...ICONS[rule.status]}>{t(`myRules.status.${rule.status}`)}</Mark>
      </p>
      <dl>
        {(["do", "do_not"] as const).map((name) => {
          const line = rule.data?.[name];
          return (
            <div key={name}>
              <dt>{t(`rule.lines.${name}`)}</dt>
              <dd>
                {show(line?.text)}{" "}
                {line && line.text !== NOT_STATED ? <LabelMark label={line.label} /> : null}
              </dd>
            </div>
          );
        })}
      </dl>
      <p className="reader-help">{t("answer.school", { school: show(rule.data?.school) })}</p>
      <RuleActions rule={rule} onChange={onChange} />
      </section>
    </li>
  );
}

export function MyRulesPage() {
  const { t } = useTranslation();
  const { data, error, reload } = useKnowledge("rule");
  // For a user with a staff role, the list also has the shared rules.
  const rules = data?.filter(({ library }) => library === "personal");
  return (
    <main className="reader-page">
      <PageTitle title={t("myRules.title")} />
      <p>{t("myRules.intro")}</p>
      {error ? <LoadError error={error} onRetry={reload} /> : null}
      {!error && !rules ? <Loading /> : null}
      {rules?.length === 0 ? <p>{t("myRules.none")}</p> : null}
      {rules && rules.length > 0 ? (
        <>
          <ModelNotice />
          <ul className="my-rules" aria-label={t("myRules.title")}>
            {rules.map((rule) => (
              <PersonalRule key={rule.item_id} rule={rule} onChange={reload} />
            ))}
          </ul>
        </>
      ) : null}
    </main>
  );
}
