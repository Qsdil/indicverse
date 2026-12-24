import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { heading, ME, renderAt, stubApi, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const PATH = "/staff/reading";
const START = `${PATH}?edition=GITA&chapter=2&verse=47`;
const api2 = (verse: number, chapter = 2) =>
  `/api/v1/reading/GITA?limit=50&chapter=${chapter}&verse=${verse}`;
const WORD = `/api/v1/words?q=${encodeURIComponent("कर्म")}`;

const passage = (chapter: number, verse: number, changes: object = {}) => ({
  item_id: `p${chapter}.${verse}`,
  ref: `BG ${chapter}.${verse}`,
  chapter,
  verse,
  text_dev: "कर्म ते ॥",
  iast: "karma te ||",
  status: "approved",
  version: 1,
  translations: [
    { item_id: "t1", language: "en", translator: "A. Rao", text: "Your right is to work." },
  ],
  commentaries: [
    { item_id: "c1", language: "sa", commentator: "Śaṅkara", school: "Advaita", text: "भाष्यम्" },
  ],
  pages: [{ id: "pg1", number: 12 }],
  ...changes,
});

const EDITIONS: Answer = { body: [{ id: "e1", code: "GITA", title: "Gita Press" }] };

function open(entry: string, answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: { body: ME },
    "/api/v1/editions": EDITIONS,
    "/api/v1/study-runs?edition_id=e1": { body: [] },
    [api2(47)]: { body: { items: [passage(2, 47), passage(2, 48)], next: null } },
    ...answers,
  });
  return { api, router: renderAt(entry) };
}

const part = (name: string) => screen.queryByRole("region", { name });
const verseTitle = (ref: string) => screen.findByRole("heading", { level: 2, name: ref });

describe("ReadingPage", () => {
  it("shows the parts in order", async () => {
    open(START);
    await verseTitle("BG 2.47");
    const names = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(names).toEqual(["Page image", "Text", "Translation", "Commentary", "Study"]);
    expect(screen.getByRole("img", { name: "Image of page 12" })).toHaveAttribute(
      "src",
      "/api/v1/pages/pg1/image?variant=original",
    );
    expect(within(part("Text")!).getByText("||", { exact: false })).toBeInTheDocument();
    expect(part("Text")).toHaveTextContent("कर्म ते ॥");
    expect(part("Text")).toHaveTextContent("karma te ||");
    expect(part("Translation")).toHaveTextContent("Your right is to work.");
    expect(part("Translation")).toHaveTextContent("A. Rao");
    expect(part("Commentary")).toHaveTextContent("भाष्यम्");
    expect(screen.queryByText("BG 2.48")).not.toBeInTheDocument();
  });

  it("hidden columns stay in the url", async () => {
    const { router } = open(`${START}&hide=commentary`, {
      [api2(48)]: { body: { items: [passage(2, 48)], next: null } },
    });
    const user = userEvent.setup();
    await verseTitle("BG 2.47");
    expect(part("Commentary")).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Commentary" })).not.toBeChecked();

    await user.click(screen.getByRole("checkbox", { name: "Page image" }));
    expect(part("Page image")).not.toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get("hide")).toBe("image,commentary");

    await user.click(screen.getByRole("button", { name: "Next verse" }));
    await verseTitle("BG 2.48");
    expect(part("Page image")).not.toBeInTheDocument();
    expect(part("Commentary")).not.toBeInTheDocument();

    await user.click(screen.getByRole("checkbox", { name: "Commentary" }));
    expect(part("Commentary")).toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get("hide")).toBe("image");
  });

  it("missing translation shows Not stated", async () => {
    const bare = passage(2, 47, { translations: [], commentaries: [], pages: [], iast: "" });
    open(START, { [api2(47)]: { body: { items: [bare], next: null } } });
    await verseTitle("BG 2.47");
    for (const name of ["Page image", "Translation", "Commentary", "Text"]) {
      expect(within(part(name)!).getByText("Not stated")).toBeInTheDocument();
    }
  });

  it("word click shows entries", async () => {
    const entry = {
      dictionary: "MW",
      headword: "कर्मन्",
      grammar: "n.",
      senses: ["act", "work"],
    };
    const { api } = open(START, {
      [WORD]: { body: [{ form: "कर्म", lemma: "कर्मन्", grammar: "n.", entries: [entry] }] },
    });
    const user = userEvent.setup();
    await verseTitle("BG 2.47");
    // A danda is not a word.
    expect(screen.queryByRole("button", { name: "॥" })).not.toBeInTheDocument();
    const word = screen.getByRole("button", { name: "कर्म" });
    await user.click(word);
    const entries = await screen.findByRole("region", { name: "Dictionary entries for कर्म" });
    expect(await within(entries).findByText("कर्मन्")).toBeInTheDocument();
    expect(entries).toHaveTextContent("MW");
    expect(entries).toHaveTextContent("n.");
    expect(within(entries).getAllByRole("listitem").map((li) => li.textContent)).toEqual(
      expect.arrayContaining(["act", "work"]),
    );
    expect(word).toHaveAttribute("aria-pressed", "true");
    expect(api.count(WORD)).toBeGreaterThan(0);

    await user.click(word);
    expect(part("Dictionary entries for कर्म")).not.toBeInTheDocument();
  });

  it("word with no entry says so", async () => {
    open(START, {
      [WORD]: {
        body: [{ form: "कर्म", lemma: "Not stated", grammar: "Not stated", entries: [] }],
      },
    });
    await verseTitle("BG 2.47");
    await userEvent.click(screen.getByRole("button", { name: "कर्म" }));
    expect(await screen.findByText("No dictionary has this word.")).toBeInTheDocument();
  });

  it("keyboard moves to the next verse", async () => {
    const { router } = open(START, {
      [api2(48)]: { body: { items: [passage(2, 48), passage(3, 1)], next: null } },
      [api2(1, 3)]: { body: { items: [passage(3, 1)], next: null } },
    });
    const user = userEvent.setup();
    await verseTitle("BG 2.47");
    await user.keyboard("{ArrowRight}");
    await verseTitle("BG 2.48");
    expect(router.state.location.search).toBe("?edition=GITA&chapter=2&verse=48");
    await user.keyboard("{ArrowRight}");
    await verseTitle("BG 3.1");
    const next = screen.getByRole("button", { name: "Next verse" });
    expect(next).toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{ArrowRight}");
    expect(router.state.location.search).toBe("?edition=GITA&chapter=3&verse=1");
  });

  it("next verse moves past a passage with no number", async () => {
    const colophon = passage(2, 0, { item_id: "end", ref: "BG 2 end", verse: null });
    const { router } = open(START, {
      [api2(47)]: { body: { items: [passage(2, 47), colophon, passage(3, 1)], next: null } },
      [api2(1, 3)]: { body: { items: [passage(3, 1)], next: null } },
    });
    await verseTitle("BG 2.47");
    await userEvent.click(screen.getByRole("button", { name: "Next verse" }));
    await verseTitle("BG 3.1");
    expect(router.state.location.search).toBe("?edition=GITA&chapter=3&verse=1");
  });

  it("arrow keys in a control do not move the verse", async () => {
    const { router } = open(START);
    const user = userEvent.setup();
    await verseTitle("BG 2.47");
    screen.getByRole("region", { name: "Image of page 12" }).focus();
    await user.keyboard("{ArrowRight}");
    screen.getByRole("spinbutton", { name: "Verse" }).focus();
    await user.keyboard("{ArrowRight}");
    await user.keyboard("{Alt>}{ArrowRight}{/Alt}");
    expect(router.state.location.search).toBe("?edition=GITA&chapter=2&verse=47");
  });

  it("opens the chapter and verse of the form", async () => {
    const { router } = open(PATH, {
      "/api/v1/reading/GITA?limit=50&chapter=2&verse=47": {
        body: { items: [passage(2, 47)], next: null },
      },
    });
    const user = userEvent.setup();
    await heading("Reading");
    await screen.findByRole("option", { name: "GITA: Gita Press" });
    await user.selectOptions(screen.getByRole("combobox", { name: "Edition" }), "GITA");
    await user.type(screen.getByRole("spinbutton", { name: "Chapter" }), "2");
    await user.type(screen.getByRole("spinbutton", { name: "Verse" }), "47");
    await user.click(screen.getByRole("button", { name: "Open" }));
    await verseTitle("BG 2.47");
    expect(router.state.location.search).toBe("?edition=GITA&chapter=2&verse=47");
  });

  it("says when the edition has no passage at this place", async () => {
    open(START, { [api2(47)]: { body: { items: [passage(3, 1)], next: null } } });
    expect(await screen.findByText("This edition has no passage at 2.47.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 2, name: "BG 3.1" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next verse" })).toBeEnabled();
  });
});
