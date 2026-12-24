import { useId, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { RULE_LINES, type CitedPassage, type EngineAnswer, type RuleResult } from "../api/engine";
import type { UiLanguage } from "../api/types";
import { CreditsRow } from "../components/CreditsRow";
import { LabelMark, LABELS } from "../components/LabelMark";
import { Nameboard } from "../components/Nameboard";
import { PageImages } from "../components/PageImages";
import { RefHandle } from "../components/RefHandle";
import { RuleLines, RuleLink, RuleMarks } from "../components/RuleLines";
import { answerLabel, isRemoved, passageAnchor, ruleHandle, textLang, useCodedText, useRuleText } from "../components/ruleText";
import { RuleTrace } from "../components/RuleTrace";
import { FirstWarnings, SchoolGroups } from "../components/SchoolGroups";
import type { ForgeState } from "../staff/ForgePage";
import { ProcedureCaution } from "./ProcedureSteps";

type QuestionOf = (fact: string) => string;

/** A message about the safety of the user. It stands out from the answer. */
export function SafeBox({ language, texts }: { language: UiLanguage; texts: (string | null)[] }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div role="note" className="safe-box" aria-labelledby={id}>
      <p>
        <strong id={id}>{t("ask.important")}</strong>
      </p>
      {texts.map((text) =>
        text ? (
          <p key={text} lang={language}>
            {text}
          </p>
        ) : null,
      )}
    </div>
  );
}

/** The blocked message or the care message of an answer. It can show without the answer. */
export function AnswerSafety({ answer }: { answer: EngineAnswer }) {
  const blocked = answer.verdict === "blocked";
  if (!blocked && !answer.care) return null;
  return (
    <SafeBox
      language={answer.language}
      texts={[blocked ? answer.message : null, answer.care_message, answer.support]}
    />
  );
}

interface PassageProps {
  passage: CitedPassage;
  /** The id for the links to the verse. */
  id?: string;
}

function Passage({ passage, id }: PassageProps) {
  const { t, i18n } = useTranslation();
  const lang: UiLanguage = i18n.language === "hi" ? "hi" : "en";
  return (
    <div className="passage" id={id} tabIndex={id ? -1 : undefined}>
      <Nameboard board={passage.nameboard} lang={lang} variant="filled" />
      <blockquote className="passage-verse" lang="sa">
        {passage.padas.map((pada, index) => (
          <p key={index}>{pada}</p>
        ))}
      </blockquote>
      <p className="reader-text">
        <strong>{t("translation.title")}: </strong>
        <span lang={passage.translation?.language}>{passage.translation?.text ?? t("notStated")}</span>
      </p>
      <CreditsRow credits={passage.credits} />
      {passage.page_images.length > 0 ? (
        <PageImages
          urls={passage.page_images}
          numbers={passage.page_numbers}
          reference={passage.ref}
        />
      ) : null}
    </div>
  );
}

function reasonKey(result: RuleResult): string | null {
  if (result.outcome === "shown_only") return "rule.readOnlyHelp";
  if (result.outcome === "needs_facts") return "rule.needsFacts";
  if (result.outcome === "applies") return null;
  return result.excluded ? "rule.exceptionTrue" : "rule.conditionFalse";
}

function RuleArticle({ result, questionOf }: { result: RuleResult; questionOf: QuestionOf }) {
  const { t } = useTranslation();
  const show = useRuleText();
  const id = useId();
  const reason = reasonKey(result);
  const note = useCodedText(questionOf)(result.note_code, result.note ?? "");
  const removed = isRemoved(result);
  // A rule that does not apply has only some lines.
  const names = RULE_LINES.filter((name) => result.lines[name] || result.outcome === "applies");
  return (
    <article id={`rule-${result.code}`} className="rule" aria-labelledby={id}>
      <h4 id={id}>{result.label || result.code}</h4>
      <div className="mark-row">
        <RefHandle code={ruleHandle(result)} />
        <RuleMarks result={result} />
      </div>
      {removed ? (
        <p>{t("rule.removed")}</p>
      ) : (
        <>
          {/* With steps, the caution is above them. */}
          {result.caution && result.steps.length === 0 ? <ProcedureCaution text={result.caution} /> : null}
          {reason ? <p className="rule-reason">{t(reason)}</p> : null}
          {result.is_sample ? <p>{t("rule.sampleHelp")}</p> : null}
          {result.note ? <p lang={note.lang}>{note.text}</p> : null}
          {result.passages.map((passage) => (
            <Passage key={passage.item_id} id={passageAnchor(result.code, passage.item_id)} passage={passage} />
          ))}
          <details open={result.outcome === "does_not_apply" || result.outcome === "needs_facts"}>
            <summary>{t("rule.full")}</summary>
            <div className="rule-full">
              <p>{t("answer.school", { school: show(result.school) })}</p>
              <RuleTrace result={result} questionOf={questionOf} />
              <RuleLines result={result} names={names} />
            </div>
          </details>
        </>
      )}
    </article>
  );
}

function RuleSection({ title, results, questionOf }: { title: string; results: RuleResult[]; questionOf: QuestionOf }) {
  if (results.length === 0) return null;
  return (
    <section className="answer-part">
      <h3>{title}</h3>
      {results.map((result) => (
        <RuleArticle key={result.item_id} result={result} questionOf={questionOf} />
      ))}
    </section>
  );
}

function Reasons({ answer, results }: { answer: EngineAnswer; results: RuleResult[] }) {
  const { t } = useTranslation();
  const id = useId();
  if (results.length === 0) return null;
  return (
    <section className="answer-part" aria-labelledby={id}>
      <h3 id={id}>{t("answer.reason")}</h3>
      {results.map((result) => (
        <div key={result.item_id} className="reason">
          <RuleLink rule={result} />
          <RuleLines
            result={result}
            names={["what", "why"]}
            labelOf={(name) => answerLabel(answer, result, name)}
          />
        </div>
      ))}
    </section>
  );
}

function OtherWords({ answer }: { answer: EngineAnswer }) {
  const { t } = useTranslation();
  const sentences = answer.statements.filter(({ origin }) => origin === "llm");
  if (sentences.length === 0) return null;
  return (
    <section className="answer-part">
      <h3>{t("answer.otherWords")}</h3>
      <p className="reader-help">{t("answer.otherWordsHelp")}</p>
      {sentences.map(({ text, label, sources }, index) => (
        <div key={index} className="reason">
          <p lang={answer.language}>{text}</p>
          <div className="mark-row">
            <LabelMark label={label} />
            {sources.length > 0 ? <RefHandle code={sources.join(", ")} /> : null}
          </div>
        </div>
      ))}
    </section>
  );
}

function Premises({ answer }: { answer: EngineAnswer }) {
  const { t } = useTranslation();
  if (answer.premises.length === 0) return null;
  return (
    <section className="answer-part">
      <h3>{t("answer.premise")}</h3>
      {answer.premises.map(({ said, contradicted_by }) => (
        <div key={said} className="reason">
          <p>
            {t("answer.youWrote")} <q lang={textLang(said)}>{said}</q>
          </p>
          {contradicted_by.map((claim) => (
            <div key={claim.code} className="reason">
              <p>
                {t("answer.librarySays")} <strong lang={textLang(claim.text)}>{claim.text}</strong>
              </p>
              <div className="mark-row">
                <LabelMark label="APPROVED" />
                <RefHandle code={ruleHandle(claim)} />
              </div>
              {claim.passages.map((passage) => (
                <Passage key={passage.item_id} passage={passage} />
              ))}
            </div>
          ))}
        </div>
      ))}
    </section>
  );
}

function Legend() {
  const { t } = useTranslation();
  return (
    <details>
      <summary>{t("answer.labels")}</summary>
      <dl className="label-legend">
        {LABELS.map((label) => (
          <div key={label}>
            <dt>
              <LabelMark label={label} />
            </dt>
            <dd>{t(`labels.help.${label}`)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function Message({ answer }: { answer: EngineAnswer }) {
  const { t } = useTranslation();
  if (!answer.message) return null;
  if (answer.verdict !== "no_rule") {
    return (
      <p className="answer-message" lang={answer.language}>
        {answer.message}
      </p>
    );
  }
  return (
    <>
      <div>
        {/* This text is in English in each language. */}
        <p className="answer-message" lang="en">
          {answer.message}
        </p>
        <LabelMark label="UNKNOWN" />
      </div>
      <p>{t("answer.noRuleHelp")}</p>
    </>
  );
}

/** A reader has no other page that finds a verse, so a personal rule starts from an answer. */
function OwnRule({ results }: { results: RuleResult[] }) {
  const { t } = useTranslation();
  const passages = new Map(
    results.flatMap((result) => result.passages.map(({ item_id, ref }) => [item_id, { item_id, ref }] as const)),
  );
  if (passages.size === 0) return null;
  return (
    <p>
      <Link className="rule-link" to="/forge" state={{ passages: [...passages.values()] } satisfies ForgeState}>
        {t("answer.ownRule")}
      </Link>
    </p>
  );
}

/** A limit can drop an approved exception. The reader must know this before the advice (Ruling K86). */
function MoreExceptions({ answer }: { answer: EngineAnswer }) {
  const { text, lang } = useCodedText()(answer.exceptions_note_code, answer.exceptions_note ?? "");
  return (
    <p className="answer-message" lang={lang}>
      {text}
    </p>
  );
}

interface AnswerViewProps {
  answer: EngineAnswer;
  /** A text that tells what the user changed after this answer. */
  changed: string | null;
  questionOf: QuestionOf;
  headingRef: Ref<HTMLHeadingElement>;
  onGoToFacts: () => void;
}

/** What to do comes first, then the reason, then the sources and the check of each rule. */
export function AnswerView({ answer, changed, questionOf, headingRef, onGoToFacts }: AnswerViewProps) {
  const { t } = useTranslation();
  const id = useId();
  const results = answer.groups.flatMap((group) => group.results);
  const shown = results.filter(({ outcome }) => outcome === "applies" || outcome === "shown_only");
  const outcome = (name: RuleResult["outcome"]) => results.filter((result) => result.outcome === name);
  const blocked = answer.verdict === "blocked";
  // The steps of a procedure show also if a fact is missing. The reader then sees them first.
  const factsAfterSteps = results.some((result) => result.outcome === "applies" && result.steps.length > 0);
  const moreFacts =
    answer.questions.length > 0 ? (
      <div>
        {answer.verdict === "needs_facts" ? null : <p>{t("answer.moreFacts")}</p>}
        <button type="button" className="button-secondary" onClick={onGoToFacts}>
          {t("answer.goToFacts")}
        </button>
      </div>
    ) : null;
  return (
    <section className="answer" aria-labelledby={id}>
      <h2 id={id} ref={headingRef} tabIndex={-1}>
        {t("answer.title")}
      </h2>
      {changed ? <p className="answer-message">{changed}</p> : null}
      <AnswerSafety answer={answer} />
      {blocked ? null : (
        <>
          <FirstWarnings answer={answer} />
          <Message answer={answer} />
          {factsAfterSteps ? null : moreFacts}
          {answer.search_complete ? null : <p>{t("answer.searchPart")}</p>}
          {answer.exceptions_complete ? null : <MoreExceptions answer={answer} />}
          <SchoolGroups answer={answer} outcome="applies" questionOf={questionOf} />
          {factsAfterSteps ? moreFacts : null}
          <SchoolGroups answer={answer} outcome="shown_only" questionOf={questionOf} />
          <Reasons answer={answer} results={outcome("applies").filter((result) => !isRemoved(result))} />
          <OtherWords answer={answer} />
          <Premises answer={answer} />
          <RuleSection title={t("answer.sources")} results={shown} questionOf={questionOf} />
          <RuleSection title={t("answer.needFacts")} results={outcome("needs_facts")} questionOf={questionOf} />
          <RuleSection title={t("answer.notApply")} results={outcome("does_not_apply")} questionOf={questionOf} />
          <OwnRule results={shown.filter((result) => !isRemoved(result))} />
          <Legend />
          {answer.care ? null : (
            <p className="support-line" lang={answer.language}>
              {answer.support}
            </p>
          )}
        </>
      )}
    </section>
  );
}
