import { useEffect, useId, useRef, useState, type ComponentProps, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ForgeConflict, ForgeDraft, LineChange } from "../api/forge";
import { LabelMark, Mark } from "../components/LabelMark";
import { RefHandle } from "../components/RefHandle";
import { refOf } from "../components/ruleData";
import { DataView } from "../components/RuleEditor";
import { ruleHandle, useLineName, useRuleText } from "../components/ruleText";
import type { Load } from "./hooks";
import type { StepKind } from "./forge";
import { Part } from "./PageParts";
import "./Forge.css";

/** One section of a page. Its title can take the focus. */
export function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section className="staff-part" aria-labelledby={id}>
      <h2 id={id} tabIndex={-1}>
        {title}
      </h2>
      {children}
    </section>
  );
}

/** The language model can write a wrong text, and the API does not tell who wrote a text. */
export function ModelNotice() {
  const { t } = useTranslation();
  return <Mark icon="info">{t("forge.modelText")}</Mark>;
}

export function AreaField({ label, error, ...input }: { label: string; error?: string | null } & ComponentProps<"textarea">) {
  const id = useId();
  return (
    <div className="staff-field forge-area">
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        rows={2}
        maxLength={2000}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${id}-error` : undefined}
        {...input}
      />
      {error ? (
        <p id={`${id}-error`} className="staff-error">
          {error}
        </p>
      ) : null}
    </div>
  );
}

interface TextListProps {
  /** The i18n key of the name of one text. It has the number. */
  name: string;
  add: string;
  max: number;
  values: string[];
  onChange: (values: string[]) => void;
}

/** Some texts in a list, for example the doubts. An empty text is not sent. */
export function TextList({ name, add, max, values, onChange }: TextListProps) {
  const { t } = useTranslation();
  return (
    <>
      {values.map((value, index) => (
        <AreaField
          key={index}
          label={t(name, { number: index + 1 })}
          value={value}
          onChange={(event) => onChange(values.map((old, place) => (place === index ? event.target.value : old)))}
        />
      ))}
      <button
        type="button"
        className="button-secondary"
        disabled={values.length >= max}
        onClick={() => onChange([...values, ""])}
      >
        {t(add)}
      </button>
    </>
  );
}

/** The verses of a draft. They come before each other text. */
export function Verses({ draft }: { draft: ForgeDraft }) {
  const { t } = useTranslation();
  const missing = draft.passage_item_ids.length - draft.passages.length;
  return (
    <Section title={t("forge.verses")}>
      {draft.no_source ? <p>{t("forge.noSource")}</p> : null}
      {draft.passages.map(({ item_id, ref, text, translation }) => (
        <div key={item_id} className="forge-verse">
          <RefHandle code={ref} />
          <p className="forge-verse-text" lang="sa">
            {text}
          </p>
          <p>{translation ?? t("notStated")}</p>
        </div>
      ))}
      {missing > 0 ? <p>{t("forge.missingVerses", { number: missing })}</p> : null}
    </Section>
  );
}

export function Texts({ values }: { values: string[] }) {
  const { t } = useTranslation();
  if (values.length === 0) return <p>{t("notStated")}</p>;
  return (
    <ul className="forge-texts">
      {values.map((text, index) => (
        <li key={index}>{text}</li>
      ))}
    </ul>
  );
}

/** The parts of a draft for a person who only reads them. */
export function DraftText({ draft }: { draft: ForgeDraft }) {
  const { t } = useTranslation();
  const show = useRuleText();
  return (
    <>
      <Section title={t("forge.claims")}>
        <ModelNotice />
        <p>
          <strong>{t("forge.connection")}:</strong>{" "}
          {draft.connection ? t(`forge.connections.${draft.connection}`) : t("notStated")}
        </p>
        {draft.claims.length === 0 ? <p>{t("notStated")}</p> : null}
        <ol className="forge-texts">
          {draft.claims.map((claim, index) => (
            <li key={index}>
              <span className="rule-line-text">{show(claim.text)}</span>{" "}
              <LabelMark
                label={claim.label}
                reference={
                  claim.label === "TEXT" && claim.passage_item_id
                    ? refOf(draft.passages, claim.passage_item_id)
                    : undefined
                }
              />
            </li>
          ))}
        </ol>
      </Section>
      <Section title={t("forge.rule")}>
        <ModelNotice />
        {draft.rule ? <DataView type="rule" data={draft.rule} passages={draft.passages} /> : <p>{t("notStated")}</p>}
      </Section>
      <Section title={t("forge.doubts")}>
        <ModelNotice />
        <Texts values={draft.doubts} />
        <h3>{t("forge.counterCases")}</h3>
        <Texts values={draft.counter_cases} />
      </Section>
    </>
  );
}

/** Tell each line that lost its label, and each verse that changed. */
export function Changes({ draft }: { draft: ForgeDraft }) {
  const { t } = useTranslation();
  const id = useId();
  const lineName = useLineName();
  if (draft.line_changes.length === 0) return null;
  const text = ({ line, old_label, passage_item_id }: LineChange) => {
    const ref = passage_item_id ? refOf(draft.passages, passage_item_id) : t("forge.aVerse");
    if (line === "passages") return t("forge.change.passage", { ref });
    if (line === "evidence_groups") return t("forge.change.evidence", { ref });
    const claim = /^claims\.(\d+)$/.exec(line);
    const name = claim ? t("forge.claim", { number: claim[1] }) : lineName(line);
    return old_label === "TEXT" || old_label === "COMMENTATOR"
      ? t("forge.change.label", { name, label: t(`labels.${old_label}`) })
      : t("forge.change.reference", { name });
  };
  return (
    <div className="rule-notice">
      <h2 id={id}>{t("forge.changes")}</h2>
      <ul className="forge-texts" aria-labelledby={id}>
        {draft.line_changes.map((change, index) => (
          <li key={index}>{text(change)}</li>
        ))}
      </ul>
    </div>
  );
}

/** The rules about the same subject. They are only candidates: a person must compare them. */
export function Conflicts({ load }: { load: Load<ForgeConflict[]> }) {
  const { t } = useTranslation();
  const show = useRuleText();
  return (
    <Part title={t("forge.conflicts")} load={load}>
      {(conflicts) =>
        conflicts.length === 0 ? (
          <p>{t("forge.noConflicts")}</p>
        ) : (
          <>
            <p>{t("forge.conflictsHelp")}</p>
            <ModelNotice />
            <ul className="staff-plain-list forge-conflicts">
              {conflicts.map((rule) => (
                <li key={rule.item_id}>
                  <h3>{rule.label}</h3>
                  <RefHandle code={ruleHandle(rule)} />
                  <dl className="rule-lines">
                    <div>
                      <dt>{t("rule.lines.do")}</dt>
                      <dd>{show(rule.do)}</dd>
                    </div>
                    <div>
                      <dt>{t("rule.lines.do_not")}</dt>
                      <dd>{show(rule.do_not)}</dd>
                    </div>
                  </dl>
                  {rule.contradicts.length > 0 ? (
                    <p>{t("forge.contradicts", { codes: rule.contradicts.join(", ") })}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          </>
        )
      }
    </Part>
  );
}

/** The progress of the language model. The API gives no percentage, so the time shows. */
export function Progress({ kind, start }: { kind: StepKind; start: number }) {
  const { t } = useTranslation();
  const box = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  // The button that started the step is disabled now.
  useEffect(() => {
    if (document.activeElement?.closest("h1") === null) box.current?.focus();
  }, []);
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  return (
    <div ref={box} className="rule-notice" tabIndex={-1}>
      <p role="status">
        <strong>{t(`forge.job.${kind}`)}</strong> {t("forge.job.leave")}
      </p>
      <div className="staff-progress">
        <progress aria-label={t("forge.job.name")} />
        <span>{t("forge.job.time", { minutes: Math.floor(seconds / 60), seconds: seconds % 60 })}</span>
      </div>
    </div>
  );
}
