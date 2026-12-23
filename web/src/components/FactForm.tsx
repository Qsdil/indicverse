import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { TEXT_FACTS, type FactQuestion, type Facts, type FactValue, type TextFact } from "../api/engine";
import { NOT_STATED } from "../api/types";
import { textLang } from "./ruleText";
import "./FactForm.css";

const MAX_TEXT = 500;
// JavaScript changes a number with more digits, and then a calculation would be wrong.
const MAX_DIGITS = 15;

/** Give the number of a text, or null. Devanagari digits are also digits. */
function readNumber(text: string): number | null {
  const plain = text.replace(/[०-९]/g, (digit) => String(digit.charCodeAt(0) - 0x966));
  if (!/^-?\d+(\.\d+)?$/.test(plain)) return null;
  return plain.replace(/\D/g, "").replace(/^0+/, "").length > MAX_DIGITS ? null : Number(plain);
}

/** Give the value of an entry, or undefined for an entry that is not stated or not correct. */
function readValue(fact: FactQuestion, entry: string): FactValue | undefined {
  if (entry === "") return undefined;
  if (fact.kind === "bool") return entry === "yes" ? true : entry === "no" ? false : undefined;
  if (fact.kind === "number") return readNumber(entry) ?? undefined;
  return fact.choices.length === 0 || fact.choices.includes(entry) ? entry : undefined;
}

function entryOf(value: FactValue): string {
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}

interface FieldProps {
  label: string;
  /** The language of a label from the API. */
  lang?: string;
  children: (id: string) => ReactNode;
}

function Field({ label, lang, children }: FieldProps) {
  const id = useId();
  return (
    <div className="fact">
      <label htmlFor={id} lang={lang}>
        {label}
      </label>
      {children(id)}
    </div>
  );
}

interface FactFieldProps {
  fact: FactQuestion;
  entry: string;
  invalid: boolean;
  onChange: (entry: string) => void;
}

function FactField({ fact, entry, invalid, onChange }: FactFieldProps) {
  const { t } = useTranslation();
  const id = useId();
  if (fact.kind === "bool") {
    const options = [
      { value: "yes", text: t("ask.facts.yes") },
      { value: "no", text: t("ask.facts.no") },
      { value: "", text: t("notStated") },
    ];
    return (
      <div className="fact" role="radiogroup" aria-labelledby={id}>
        <span id={id} className="fact-question" lang={textLang(fact.question)}>
          {fact.question}
        </span>
        <div className="fact-options">
          {options.map(({ value, text }) => (
            <label key={value}>
              <input
                type="radio"
                name={id}
                value={value}
                checked={(readValue(fact, entry) === undefined ? "" : entry) === value}
                onChange={() => onChange(value)}
              />
              {text}
            </label>
          ))}
        </div>
      </div>
    );
  }
  if (fact.choices.length > 0) {
    return (
      <Field label={fact.question} lang={textLang(fact.question)}>
        {(fieldId) => (
          <select id={fieldId} value={entry} onChange={(event) => onChange(event.target.value)}>
            <option value="">{t("notStated")}</option>
            {fact.choices.map((choice) => (
              <option key={choice}>{choice}</option>
            ))}
          </select>
        )}
      </Field>
    );
  }
  const isNumber = fact.kind === "number";
  return (
    <Field label={fact.question} lang={textLang(fact.question)}>
      {(fieldId) => (
        <>
          <input
            id={fieldId}
            type="text"
            inputMode={isNumber ? "decimal" : undefined}
            autoComplete="off"
            maxLength={MAX_TEXT}
            placeholder={t("notStated")}
            value={entry}
            onChange={(event) => onChange(event.target.value)}
            aria-invalid={invalid}
            aria-describedby={invalid ? `${id}-error` : undefined}
          />
          {invalid ? (
            <p id={`${id}-error`} className="fact-error">
              {t("ask.facts.number")}
            </p>
          ) : null}
        </>
      )}
    </Field>
  );
}

/** Move the focus to the first fact of the form. */
export function focusFirstFact(form: HTMLElement | null): void {
  form
    ?.querySelector(".fact")
    ?.querySelector<HTMLElement>("input:checked, input:not([type='radio']), select")
    ?.focus();
}

interface FactFormProps {
  /** The facts that the application found in the question. */
  facts: Facts;
  /** The facts that are not stated. They show first. */
  missing: FactQuestion[];
  known: FactQuestion[];
  busy: boolean;
  ref?: Ref<HTMLFormElement>;
  onChange: () => void;
  onConfirm: (facts: Facts) => void;
}

/** Each fact with a field, so that the user can change it before the answer. */
export function FactForm({ facts, missing, known, busy, ref, onChange, onConfirm }: FactFormProps) {
  const { t } = useTranslation();
  const form = useRef<HTMLFormElement>(null);
  const [texts, setTexts] = useState<Record<TextFact, string>>(() => {
    const entry = (name: TextFact) => (facts[name] === NOT_STATED ? "" : facts[name]);
    return { who: entry("who"), goal: entry("goal"), limits: entry("limits"), time: entry("time"), place: entry("place") };
  });
  const [entries, setEntries] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(facts.values).map(([name, value]) => [name, entryOf(value)])),
  );
  const [invalid, setInvalid] = useState<string[]>([]);
  // A new object for each refused form, so that the focus moves each time.
  const [refused, setRefused] = useState<{ name: string } | null>(null);
  const stated = TEXT_FACTS.filter((name) => facts[name] !== NOT_STATED);
  const others = TEXT_FACTS.filter((name) => facts[name] === NOT_STATED);

  // The focus moves after the render, so that a screen reader reads the error of the field.
  useEffect(() => {
    if (!refused) return;
    form.current?.querySelector<HTMLElement>(`[data-fact="${CSS.escape(refused.name)}"] input`)?.focus();
  }, [refused]);

  function confirm(event: FormEvent) {
    event.preventDefault();
    const all = [...missing, ...known];
    const entry = ({ name }: FactQuestion) => (entries[name] ?? "").trim();
    const wrong = all.filter(
      (fact) => fact.kind === "number" && entry(fact) !== "" && readValue(fact, entry(fact)) === undefined,
    );
    setInvalid(wrong.map(({ name }) => name));
    if (wrong.length > 0) {
      setRefused({ name: wrong[0].name });
      return;
    }
    // Send only the facts that the page shows, because the user confirms only these.
    const values = Object.fromEntries(
      all.flatMap((fact) => {
        const value = readValue(fact, entry(fact));
        return value === undefined ? [] : [[fact.name, value] as const];
      }),
    );
    const textOf = (name: TextFact) => texts[name].trim() || NOT_STATED;
    onConfirm({
      who: textOf("who"),
      goal: textOf("goal"),
      limits: textOf("limits"),
      time: textOf("time"),
      place: textOf("place"),
      values,
    });
  }

  const factField = (fact: FactQuestion) => (
    <div key={fact.name} data-fact={fact.name}>
      <FactField
        fact={fact}
        entry={entries[fact.name] ?? ""}
        invalid={invalid.includes(fact.name)}
        onChange={(entry) => {
          setEntries((old) => ({ ...old, [fact.name]: entry }));
          setInvalid((old) => old.filter((name) => name !== fact.name));
          onChange();
        }}
      />
    </div>
  );
  const textField = (name: TextFact) => (
    <Field key={name} label={t(`ask.facts.${name}`)}>
      {(id) => (
        <input
          id={id}
          type="text"
          autoComplete="off"
          maxLength={MAX_TEXT}
          placeholder={t("notStated")}
          value={texts[name]}
          onChange={(event) => {
            setTexts((old) => ({ ...old, [name]: event.target.value }));
            onChange();
          }}
        />
      )}
    </Field>
  );

  return (
    <form
      ref={(element) => {
        form.current = element;
        if (typeof ref === "function") ref(element);
        else if (ref) ref.current = element;
      }}
      className="fact-form"
      onSubmit={confirm}
    >
      {missing.length > 0 ? (
        <fieldset>
          <legend>{t("ask.facts.missing")}</legend>
          <p>{t("ask.facts.missingHelp")}</p>
          {missing.map(factField)}
        </fieldset>
      ) : (
        <p>{t("ask.facts.none")}</p>
      )}
      {known.length + stated.length > 0 ? (
        <fieldset>
          <legend>{t("ask.facts.known")}</legend>
          {known.map(factField)}
          {stated.map(textField)}
        </fieldset>
      ) : null}
      {others.length > 0 ? (
        <details>
          <summary>{t("ask.facts.more")}</summary>
          <div className="fact-more">{others.map(textField)}</div>
        </details>
      ) : null}
      <button type="submit" className="button-primary" aria-busy={busy}>
        {busy ? t("ask.working") : t("ask.facts.confirm")}
      </button>
    </form>
  );
}
