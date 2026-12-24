import { STEP_LINES, type StepLineName } from "../api/engine";
import type {
  AnswerStep,
  Asked,
  CitedPassage,
  EngineAnswer,
  FactQuestion,
  RuleLine,
  RuleResult,
  TraceStep,
} from "../api/engine";

export const FEARS: FactQuestion = {
  name: "fears_result",
  question: "Do you worry about the result of your work?",
  kind: "bool",
  choices: [],
};
export const DANGER: FactQuestion = {
  name: "person_in_danger",
  question: "Are you or another person in danger now?",
  kind: "bool",
  choices: [],
};

export const NO_FACTS = {
  who: "Not stated",
  goal: "Not stated",
  limits: "Not stated",
  time: "Not stated",
  place: "Not stated",
  values: {},
};

const SUPPORT = "If you need help, speak to a person you trust.";

export function asked(change: Partial<Asked> = {}): Asked {
  return {
    situation_id: "s1",
    language: "en",
    facts: { ...NO_FACTS, who: "a student", values: { fears_result: true } },
    known: [FEARS],
    questions: [DANGER],
    support: SUPPORT,
    care: false,
    care_message: null,
    llm_available: true,
    answer: null,
    ...change,
  };
}

export const PASSAGE: CitedPassage = {
  item_id: "p1",
  ref: "BG 2.47",
  nameboard: {
    dev: "भगवद्गीता २.४७",
    iast: "Bhagavad Gītā 2.47",
    en: "Bhagavad Gita 2.47",
    hi: "भगवद्गीता २.४७",
  },
  edition: { code: "BG-1", title: "Gita, Besant", year: 1922 },
  padas: ["कर्मण्येवाधिकारस्ते", "मा फलेषु कदाचन"],
  translation: {
    text: "Thy business is with the action only.",
    translator: "Annie Besant",
    language: "en",
  },
  credits: { edition: "Gita, Besant", translator: "Annie Besant", approver: "Asha", version: 2 },
  page_images: [],
  page_numbers: [],
};

export function line(text: string, change: Partial<RuleLine> = {}): RuleLine {
  return { text, label: "INFERENCE", passage_item_id: null, ...change };
}

export function step(change: Partial<TraceStep> = {}): TraceStep {
  return {
    part: "condition",
    path: "",
    op: "eq",
    fact: "fears_result",
    expected: true,
    given: true,
    value: "true",
    reason: null,
    ...change,
  };
}

export function rule(change: Partial<RuleResult> = {}): RuleResult {
  const none = line("Not stated");
  return {
    item_id: "r1",
    code: "RULE-0001",
    version: 3,
    label: "Fear of a result",
    school: "Not stated",
    rule_type: "CONDITIONAL",
    library: "shared",
    outcome: "applies",
    trace: [step()],
    excluded: false,
    lines: {
      what: line("Thy business is with the action only", { label: "TEXT", passage_item_id: "p1" }),
      why: line("You cannot fully control the result."),
      how: line("Write one small task."),
      when: none,
      where: none,
      who: none,
      do: line("Do the next part of your work today."),
      do_not: line("Do not stop the work."),
      condition: line("You worry about the result."),
      exception: line("If you are in danger, get help now."),
      voice: none,
      reference: none,
    },
    passages: [PASSAGE],
    computed: null,
    note: null,
    note_code: null,
    is_sample: false,
    marks: [],
    exceptions: [],
    caution: null,
    purpose: null,
    materials: [],
    steps: [],
    ...change,
  };
}

export function answerStep(id: string, action: string, change: Partial<AnswerStep> = {}): AnswerStep {
  const none = Object.fromEntries(STEP_LINES.map((name) => [name, line("Not stated")])) as Record<StepLineName, RuleLine>;
  return { ...none, id, action: line(action), next: [], computed: null, note: null, note_code: null, next_step: null, ...change };
}

export const CAUTION = "Use this procedure at your own risk. If you are not sure, speak to an expert first.";

/** A procedure with a decision after its first step. */
export function procedure(change: Partial<RuleResult> = {}): RuleResult {
  const none = Object.fromEntries(Object.keys(rule().lines).map((name) => [name, line("Not stated")]));
  return rule({
    code: "RULE-0009",
    item_id: "r9",
    label: "A light evening meal",
    rule_type: "PROCEDURE",
    lines: { ...none, what: line("Eat a small meal."), do_not: line("Do not eat late.") },
    caution: CAUTION,
    purpose: line("Eat in moderation."),
    materials: [line("Warm food.")],
    steps: [
      answerStep("check", "Ask if you are hungry.", {
        why: line("A habit is not hunger.", { label: "TEXT", passage_item_id: "p1" }),
        next: [
          { condition_expr: { eq: ["is_hungry", true] }, go_to: "eat" },
          { condition_expr: { eq: ["is_hungry", false] }, go_to: "wait" },
        ],
        next_step: "eat",
      }),
      answerStep("wait", "Wait for some time.", {
        next: [{ condition_expr: { eq: ["is_hungry", false] }, go_to: "check" }],
        next_step: "eat",
      }),
      answerStep("eat", "Eat slowly.", { caution: line("Do not drink cold water.", { label: "COMMENTATOR" }) }),
    ],
    ...change,
  });
}

/** Give an answer. Its statements come from the rules that apply, as in the backend. */
export function answer(
  results: RuleResult[],
  change: Partial<EngineAnswer> = {},
): EngineAnswer {
  const schools = [...new Set(results.map((result) => result.school))];
  const names = ["do", "do_not", "what", "why", "how", "exception"] as const;
  return {
    id: "a1",
    verdict: "answered",
    language: "en",
    message: null,
    support: SUPPORT,
    care: false,
    care_message: null,
    query_class: "interpretation",
    facts: NO_FACTS,
    groups: schools.map((school) => ({
      school,
      results: results.filter((result) => result.school === school),
      conflicts_with: [],
    })),
    questions: [],
    statements: results
      .filter((result) => result.outcome === "applies" || result.excluded)
      .flatMap((result) =>
        (result.excluded ? (["exception"] as const) : names).flatMap((name) => {
          const found = result.lines[name];
          if (!found || found.text === "Not stated") return [];
          return [
            {
              text: found.text,
              label: found.label === "INFERENCE" ? ("INFERENCE" as const) : ("APPROVED" as const),
              sources: [result.code],
              origin: "rule" as const,
            },
          ];
        }),
      ),
    premises: [],
    llm_used: false,
    search_complete: true,
    exceptions_complete: true,
    exceptions_note: null,
    exceptions_note_code: null,
    ...change,
  };
}
