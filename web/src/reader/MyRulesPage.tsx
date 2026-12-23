import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { KnowledgeRule, NodeStatus } from "../api/engine";
import { LabelMark, Mark, type IconName } from "../components/LabelMark";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { ruleHandle, useRuleText } from "../components/ruleText";
import { NOT_STATED } from "../api/types";
import { PageTitle } from "../staff/PageTitle";
import { useStaffRequest } from "../staff/session";
import { LoadError } from "../staff/StaffParts";

// LIST_LIMIT in backend/app/modules/knowledge/service.py.
const PART = 200;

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

type State = { rules?: KnowledgeRule[]; error?: unknown };

/** Read all the parts of the list. For a user with a staff role, it also has the shared rules. */
function usePersonalRules() {
  const request = useStaffRequest();
  const [state, setState] = useState<State>({});
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    async function read() {
      const found: KnowledgeRule[] = [];
      for (let offset = 0; active; offset += PART) {
        const part = await request<KnowledgeRule[]>(`/api/v1/knowledge?type=rule&offset=${offset}`);
        found.push(...part.filter(({ library }) => library === "personal"));
        if (part.length < PART) break;
      }
      return found;
    }
    read().then(
      (rules) => {
        if (active) setState({ rules });
      },
      (error: unknown) => {
        if (active) setState({ error });
      },
    );
    return () => {
      active = false;
    };
  }, [request, attempt]);

  const reload = useCallback(() => {
    setState({});
    setAttempt((value) => value + 1);
  }, []);
  return { ...state, reload };
}

function PersonalRule({ rule }: { rule: KnowledgeRule }) {
  const { t } = useTranslation();
  const show = useRuleText();
  return (
    <li>
      <h2>{rule.label}</h2>
      <p className="mark-row">
        <RefHandle code={ruleHandle(rule)} />
        <Mark {...ICONS[rule.status]}>{t(`myRules.status.${rule.status}`)}</Mark>
      </p>
      <dl>
        {(["do", "do_not"] as const).map((name) => {
          const line = rule.data[name];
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
      <p className="reader-help">{t("answer.school", { school: show(rule.data.school) })}</p>
    </li>
  );
}

export function MyRulesPage() {
  const { t } = useTranslation();
  const { rules, error, reload } = usePersonalRules();
  return (
    <main className="reader-page">
      <PageTitle title={t("myRules.title")} />
      <p>{t("myRules.intro")}</p>
      {error ? <LoadError error={error} onRetry={reload} /> : null}
      {!error && !rules ? <Loading /> : null}
      {rules?.length === 0 ? <p>{t("myRules.none")}</p> : null}
      {rules && rules.length > 0 ? (
        <ul className="my-rules" aria-label={t("myRules.title")}>
          {rules.map((rule) => (
            <PersonalRule key={rule.item_id} rule={rule} />
          ))}
        </ul>
      ) : null}
    </main>
  );
}
