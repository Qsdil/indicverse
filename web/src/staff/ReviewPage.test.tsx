import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { textKey, type ReviewItem } from "./review";
import {
  refusal,
  errorAnswer,
  heading,
  held,
  ME,
  NOT_LOGGED_IN,
  renderAt,
  sentJson,
  stubApi,
  type Answer,
} from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const LIST = "/api/v1/review?status=open";
const TEXT = {
  ref: "BG 2.47",
  padas: ["कर्मण्येवाधिकारस्ते", "मा फलेषु कदाचन"],
  text_dev: "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन",
  iast: "karmaṇyevādhikāraste mā phaleṣu kadācana",
};

function item(n: number, changes: object = {}) {
  return {
    text: { ...TEXT, ref: `BG 2.${46 + n}` },
    id: `r${n}`,
    item_type: "passage",
    item_id: `p${n}`,
    version: 1,
    area: "mathematics",
    risk: "normal",
    required_approvals: 1,
    status: "open",
    author_id: "author",
    can_decide: !("status" in changes),
    cannot_decide_reason: "status" in changes ? "not_open" : null,
    created_at: "2026-12-01T10:00:00Z",
    approvals: [],
    judgement_needed: false,
    judgement_item_id: null,
    judgements: [],
    sources: [],
    no_source: false,
    issues: [],
    ...changes,
  };
}

const version = (n: number, status: string, changes: object = {}) => ({
  item_id: "p1",
  edition_id: "e1",
  ref: "BG 2.47",
  chapter: 2,
  verse: 47,
  padas: [`पाठ ${n}`],
  text_dev: `पाठ ${n}`,
  iast: "pāṭha",
  status,
  version: n,
  created_at: `2026-11-0${n}T10:00:00Z`,
  change_reason: null,
  released_at: null,
  decided_at: null,
  decision_note: null,
  ...changes,
});

const decisionPath = (n: number) => `/api/v1/review/r${n}/decision`;

function open(answers: Record<string, Answer | Answer[]> = {}, path = "/staff/review") {
  const api = stubApi({
    me: { body: ME },
    [LIST]: { body: [item(1), item(2), item(3)] },
    "/api/v1/passages/p1/versions": { body: [version(1, "draft")] },
    "/api/v1/passages/p2/versions": { body: [version(1, "draft")] },
    "/api/v1/passages/p3/versions": { body: [version(1, "draft")] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}

const detail = (n = 1) => screen.findByRole("region", { name: `BG 2.${46 + n}` });
const approve = () => screen.findByRole("button", { name: "Approve" });

describe("ReviewPage", () => {
  it("shows source before actions", async () => {
    open();
    const panel = await detail();
    const dev = within(panel).getByText("मा फलेषु कदाचन");
    const iast = within(panel).getByText(TEXT.iast);
    const actions = within(panel).getByRole("group", { name: "Decision" });
    expect(dev.compareDocumentPosition(iast)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(iast.compareDocumentPosition(actions)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(
      within(actions)
        .getAllByRole("button")
        .map((button) => button.getAttribute("aria-label") ?? button.firstChild?.textContent),
    ).toEqual(["Approve", "Reject", "Add detail", "Ask expert"]);
  });

  const translation = (passage: object | null) =>
    item(1, {
      item_type: "translation",
      text: { ref: "BG 2.47", language: "en", translator: "E. Arnold", text: "Let right deeds", passage },
    });

  it("shows the source verse before a translation", async () => {
    const passage = {
      text_dev: TEXT.text_dev,
      iast: TEXT.iast,
      version: 3,
      status: "released",
      edition_code: "BG-GP",
    };
    open({ [LIST]: { body: [translation(passage)] } });
    const panel = await detail();
    const dev = within(panel).getByText(TEXT.text_dev);
    const iast = within(panel).getByText(TEXT.iast);
    const text = within(panel).getByText("Let right deeds");
    expect(dev).toHaveAttribute("lang", "sa");
    expect(text).toHaveAttribute("lang", "en");
    expect(dev.compareDocumentPosition(iast)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(iast.compareDocumentPosition(text)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(within(panel).getByText("Verse of edition BG-GP, version 3")).toBeInTheDocument();
    expect(within(panel).getByText("Released")).toBeInTheDocument();
    expect(within(panel).getByText(/E\. Arnold/)).toBeInTheDocument();
  });

  it("says when a translation has no source verse", async () => {
    open({ [LIST]: { body: [translation(null)] } });
    const panel = await detail();
    expect(
      within(panel).getByText("The source verse of this text does not exist."),
    ).toBeInTheDocument();
    expect(within(panel).getByText("Let right deeds")).toBeInTheDocument();
  });

  it("reject is one click", async () => {
    const { api } = open({
      [decisionPath(1)]: { body: item(1, { status: "rejected" }) },
    });
    await detail();
    await userEvent.type(screen.getByLabelText("Note (optional)"), "wrong verse");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("BG 2.47: the decision is saved.")).toBeInTheDocument();
    expect(sentJson(api, decisionPath(1))).toEqual({ decision: "reject", note: "wrong verse" });
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(within(await detail()).getAllByText("Rejected").length).toBeGreaterThan(0);
    // The buttons are gone, so the focus must not be lost.
    expect(screen.getByRole("heading", { level: 2, name: /BG 2\.47/ })).toHaveFocus();
  });

  it("sends no note when the field is empty", async () => {
    const { api } = open({ [decisionPath(1)]: { body: item(1, { status: "approved" }) } });
    await userEvent.click(await approve());
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(sentJson(api, decisionPath(1))).toEqual({ decision: "approve", note: null });
  });

  it("needs a note for more detail", async () => {
    const { api } = open({ [decisionPath(1)]: { body: item(1) } });
    await detail();
    await userEvent.click(screen.getByRole("button", { name: "Add detail" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Write the detail in the note field first.");
    expect(screen.getByLabelText("Note (optional)")).toHaveFocus();
    expect(api.count(decisionPath(1))).toBe(0);
  });

  it("old versions are struck", async () => {
    const { api } = open({
      [LIST]: { body: [item(1, { version: 4 })] },
      "/api/v1/passages/p1/versions": {
        body: [
          version(1, "replaced"),
          version(2, "rejected", {
            change_reason: "a new reading",
            decided_at: "2026-11-10T10:00:00Z",
            decision_note: "a missing sign",
          }),
          version(3, "released", {
            change_reason: "the sandhi was wrong",
            released_at: "2026-11-20T10:00:00Z",
          }),
          version(4, "draft", { change_reason: "a typing error" }),
        ],
      },
    });
    const history = await screen.findByRole("list", { name: "Version history" });
    const rows = within(history).getAllByRole("listitem");
    expect(rows).toHaveLength(4);
    const [v4, v3, v2, v1] = rows;
    expect(v1.querySelector("s")).toHaveTextContent("पाठ 1");
    // Version 2 was rejected, so it did not replace version 1.
    expect(v1).toHaveTextContent("Replaced by version 3. Reason: the sandhi was wrong");
    expect(v1).toHaveTextContent("Release date of version 3: Nov 20, 2026");
    expect(v2.querySelector("s")).toHaveTextContent("पाठ 2");
    expect(v2).toHaveTextContent("Rejected. Reason: a missing sign");
    expect(v2).toHaveTextContent("Nov 10, 2026");
    expect(v2).toHaveTextContent("Reason for this version: a new reading");
    // Version 3 is the public version until version 4 is released.
    expect(v3.querySelector("s")).toBeNull();
    expect(v4.querySelector("s")).toBeNull();
    expect(v4).toHaveTextContent("Reason for this version: a typing error");
    expect(v4).toHaveTextContent("Nov 4, 2026");
    // The versions have all the data, so the page reads no list of review items for them.
    expect(api.count("/api/v1/review?area=mathematics")).toBe(0);
  });

  it("does not strike an approved version because of a newer rejected version", async () => {
    open({
      [LIST]: { body: [item(1, { version: 2 })] },
      "/api/v1/passages/p1/versions": { body: [version(1, "approved"), version(2, "rejected")] },
    });
    const history = await screen.findByRole("list", { name: "Version history" });
    const [v2, v1] = within(history).getAllByRole("listitem");
    expect(v1.querySelector("s")).toBeNull();
    expect(v1).not.toHaveTextContent("is newer");
    expect(v2.querySelector("s")).toHaveTextContent("पाठ 2");
  });

  it("says Not stated for a missing reason, note, or date", async () => {
    open({
      [LIST]: { body: [item(1, { version: 3 })] },
      "/api/v1/passages/p1/versions": {
        body: [version(1, "draft"), version(2, "rejected"), version(3, "draft")],
      },
    });
    const history = await screen.findByRole("list", { name: "Version history" });
    const [v3, v2, v1] = within(history).getAllByRole("listitem");
    expect(v1).toHaveTextContent("Version 3 is newer. Reason: Not stated · Date of version 3: Nov 3, 2026");
    expect(v1).not.toHaveTextContent("Reason for this version");
    expect(v2).toHaveTextContent("Rejected. Reason: Not stated · Date: Not stated");
    expect(v3).toHaveTextContent("Reason for this version: Not stated");
  });

  it("keeps the actions when the history does not load", async () => {
    open({ "/api/v1/passages/p1/versions": [errorAnswer(500, "x"), errorAnswer(500, "x"), { body: [version(1, "draft")] }] });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The request did not finish.");
    expect(await heading("Review")).toHaveFocus();
    expect(await approve()).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("list", { name: "Version history" })).toBeInTheDocument();
  });

  it("shows the decisions and the notes of other persons", async () => {
    const approvals = [
      { approver_id: "u9", role: "expert", decision: "ask_expert", note: "Is this sandhi correct?", at: "2026-12-02T10:00:00Z" },
    ];
    open({ [LIST]: { body: [item(1, { risk: "high", required_approvals: 2, approvals })] } });
    const panel = await detail();
    expect(within(panel).getByText(/Is this sandhi correct/)).toBeInTheDocument();
    expect(within(panel).getByText(/0 of 2 approvals/)).toBeInTheDocument();
  });
});

describe("ReviewPage shortcuts", () => {
  it("moves with j and k, and keeps the item in the URL", async () => {
    const { router } = open();
    await detail(1);
    expect(screen.getByText("Next")).toBeInTheDocument();
    expect(screen.getByText("Previous")).toBeInTheDocument();
    await userEvent.keyboard("j");
    await detail(2);
    expect(router.state.location.search).toBe("?item=r2");
    expect(screen.getByRole("button", { name: /^BG 2\.48/ })).toHaveFocus();
    await userEvent.keyboard("jj");
    await detail(3);
    await userEvent.keyboard("k");
    await detail(2);
  });

  it("does not load the list again when the item changes", async () => {
    const { api } = open();
    await detail(1);
    const before = api.count(LIST);
    await userEvent.keyboard("j");
    await detail(2);
    expect(api.count(LIST)).toBe(before);
  });

  it("approves with a and rejects with r", async () => {
    const { api } = open({
      [decisionPath(1)]: { body: item(1, { status: "approved" }) },
      [decisionPath(2)]: { body: item(2, { status: "rejected" }) },
    });
    await detail();
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    await userEvent.keyboard("j");
    await detail(2);
    await userEvent.keyboard("r");
    await screen.findByText("BG 2.48: the decision is saved.");
    expect(sentJson(api, decisionPath(1))).toMatchObject({ decision: "approve" });
    expect(sentJson(api, decisionPath(2))).toMatchObject({ decision: "reject" });
  });

  it("ignores the keys in a field and with Ctrl, Alt, or Meta", async () => {
    const { api } = open();
    await detail();
    await userEvent.type(screen.getByLabelText("Note (optional)"), "jar");
    screen.getByLabelText("Show").focus();
    await userEvent.keyboard("a");
    await heading("Review").then((title) => title.focus());
    await userEvent.keyboard("{Control>}a{/Control}{Alt>}r{/Alt}{Meta>}r{/Meta}");
    expect(api.count(decisionPath(1))).toBe(0);
    expect(screen.getByLabelText("Note (optional)")).toHaveValue("jar");
  });

  it("ignores a key that the user holds", async () => {
    const { api } = open();
    await detail();
    fireEvent.keyDown(document.body, { key: "a", repeat: true });
    expect(api.count(decisionPath(1))).toBe(0);
  });

  it("ignores a second decision while one is in progress", async () => {
    let finish = () => {};
    const after = new Promise<void>((resolve) => (finish = resolve));
    const { api } = open({ [decisionPath(1)]: { after, body: item(1, { status: "approved" }) } });
    await detail();
    await userEvent.keyboard("ar");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.keyboard("ja");
    expect(api.count(decisionPath(1))).toBe(1);
    expect(api.count(decisionPath(2))).toBe(0);
    finish();
    expect(await screen.findByText("BG 2.47: the decision is saved.")).toBeInTheDocument();
    // The user is at a different item now. The answer must not move the user.
    await detail(2);
  });
});

describe("ReviewPage shortcuts and the visible text", () => {
  const VIEW = 768;
  let top = 0;
  let height = 200;
  const scrolled = vi.fn();

  /** Give the source block a place in a window of 768px. A scroll to it puts it at the top. */
  beforeEach(() => {
    scrolled.mockReset();
    vi.stubGlobal("innerHeight", VIEW);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() =>
      DOMRect.fromRect({ x: 0, y: top, width: 300, height }),
    );
    Element.prototype.scrollIntoView = function () {
      scrolled(this.className);
      top = 64;
    };
  });
  afterEach(() => {
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  });

  const place = (newTop: number, newHeight: number) => {
    top = newTop;
    height = newHeight;
  };
  const answers = { [decisionPath(1)]: { body: item(1, { status: "approved" }) } };

  it.each([
    ["below the window", 900, 200],
    ["above the window", -300, 200],
    ["partly below the window", 700, 200],
    ["partly above the window", -20, 200],
    ["taller than the window, with its start below", 760, 2000],
  ])("scrolls to a text that is %s, and decides on the next key", async (_, y, h) => {
    place(y, h);
    const { api } = open(answers);
    await detail();
    const focused = document.activeElement;
    await userEvent.keyboard("a");
    expect(scrolled.mock.calls).toEqual([["staff-source"]]);
    expect(document.activeElement).toBe(focused);
    expect(api.count(decisionPath(1))).toBe(0);
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(api.count(decisionPath(1))).toBe(1);
  });

  it("tells a screen reader when the first key only scrolls", async () => {
    place(900, 200);
    open(answers);
    await detail();
    expect(screen.queryByText("The text is now in view. Press the key again to decide.")).toBeNull();
    await userEvent.keyboard("a");
    await screen.findByText("The text is now in view. Press the key again to decide.");
    expect(screen.getByText("The text is now in view. Press the key again to decide.")).toHaveAttribute("role", "status");
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(screen.queryByText("The text is now in view. Press the key again to decide.")).toBeNull();
  });

  it("needs the start of the text again after a new version of the verse", async () => {
    place(100, 2000);
    const { api } = open({
      [decisionPath(1)]: { body: item(1, { version: 2 }) },
    });
    await detail();
    place(-1500, 2000);
    fireEvent.scroll(window);
    await userEvent.keyboard("a");
    await waitFor(() => expect(api.count(decisionPath(1))).toBe(1));
    await screen.findByText("BG 2.47: the decision is saved.");
    await userEvent.keyboard("a");
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect(api.count(decisionPath(1))).toBe(1);
  });

  it("decides on a tall text after the user saw its start", async () => {
    place(100, 2000);
    const { api } = open(answers);
    await detail();
    place(-1500, 2000);
    fireEvent.scroll(window);
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(scrolled).not.toHaveBeenCalled();
    expect(api.count(decisionPath(1))).toBe(1);
  });

  it("sees the start of a tall text when the user scrolls to it", async () => {
    place(900, 2000);
    open(answers);
    await detail();
    place(100, 2000);
    fireEvent.scroll(window);
    place(-1500, 2000);
    fireEvent.scroll(window);
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(scrolled).not.toHaveBeenCalled();
  });

  it("sees a scroll that occurs immediately after the text shows", async () => {
    place(900, 2000);
    const shown = new MutationObserver(() => {
      if (!screen.queryByRole("region", { name: "BG 2.47" })) return;
      shown.disconnect();
      place(100, 2000);
      window.dispatchEvent(new Event("scroll"));
      place(-1500, 2000);
    });
    shown.observe(document.body, { childList: true, subtree: true });
    open(answers);
    await detail();
    await userEvent.keyboard("a");
    await screen.findByText("BG 2.47: the decision is saved.");
    expect(scrolled).not.toHaveBeenCalled();
  });

  it("needs the start of the new text after the item changes", async () => {
    place(100, 2000);
    const { api } = open();
    await detail(1);
    place(-1500, 2000);
    await userEvent.keyboard("j");
    await detail(2);
    await userEvent.keyboard("r");
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect(api.count(decisionPath(2))).toBe(0);
  });
});

describe("ReviewPage late answers", () => {
  it("ignores the list of an earlier filter", async () => {
    const slow = held({ body: [item(1)] });
    open({
      [LIST]: slow.answer,
      "/api/v1/review?status=rejected": { body: [item(3, { status: "rejected" })] },
    });
    await userEvent.selectOptions(await screen.findByLabelText("Show"), "Rejected");
    await detail(3);
    await slow.release();
    expect(await detail(3)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "BG 2.47" })).not.toBeInTheDocument();
  });

  it("keeps the focus on the filter during the load", async () => {
    const slow = held({ body: [item(3, { status: "rejected" })] });
    open({ "/api/v1/review?status=rejected": slow.answer });
    await detail(1);
    await userEvent.selectOptions(screen.getByLabelText("Show"), "Rejected");
    expect(await screen.findByText("Loading…")).toBeInTheDocument();
    expect(screen.getByLabelText("Show")).toHaveFocus();
    await slow.release();
    await detail(3);
    expect(screen.getByLabelText("Show")).toHaveFocus();
  });

  it("ignores the history of an earlier item", async () => {
    const slow = held({ body: [version(7, "draft")] });
    open({ "/api/v1/passages/p1/versions": slow.answer });
    await detail(1);
    await userEvent.keyboard("j");
    const history = await screen.findByRole("list", { name: "Version history" });
    expect(history).toHaveTextContent("Version 1");
    await slow.release();
    expect(screen.getByRole("list", { name: "Version history" })).toHaveTextContent("Version 1");
    expect(screen.queryByText("Version 7")).not.toBeInTheDocument();
  });
});

describe("ReviewPage shortcut switch", () => {
  const toggle = () => screen.findByRole("switch", { name: "Keyboard shortcuts" });

  it("is on at first, and stops the keys and the hints when it is off", async () => {
    const { api } = open();
    expect(await toggle()).toBeChecked();
    await userEvent.click(await toggle());
    expect(await toggle()).not.toBeChecked();
    expect(screen.queryByText("Next")).not.toBeInTheDocument();
    expect(document.querySelector("kbd")).toBeNull();
    expect(screen.getByRole("button", { name: "Reject" })).not.toHaveAttribute("aria-keyshortcuts");
    expect(await approve()).not.toHaveAttribute("aria-keyshortcuts");
    (await heading("Review")).focus();
    await userEvent.keyboard("jar");
    await detail(1);
    expect(api.count(decisionPath(1))).toBe(0);
  });

  it("is there when the list is empty and ?item= opens a detail", async () => {
    open(
      { [LIST]: { body: [] }, "/api/v1/review/r1": { body: item(1) } },
      "/staff/review?item=r1",
    );
    await detail(1);
    expect(await toggle()).toBeChecked();
  });

  it("keeps the value for the next visit", async () => {
    const { router } = open();
    await userEvent.click(await toggle());
    await router.navigate("/staff/register");
    await heading("Register");
    await router.navigate("/staff/review");
    expect(await toggle()).not.toBeChecked();
    await userEvent.click(await toggle());
    expect(screen.getByText("Next")).toBeInTheDocument();
    await router.navigate("/staff/register");
    await heading("Register");
    await router.navigate("/staff/review");
    expect(await toggle()).toBeChecked();
  });

  it("works when the browser blocks the storage", async () => {
    const blocked = () => {
      throw new Error("blocked");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    open();
    await userEvent.click(await toggle());
    expect(await toggle()).not.toBeChecked();
  });
});

describe("ReviewPage permissions and errors", () => {
  it.each([
    ["study_starter", "You started this study run.", "यह अध्ययन आपने शुरू किया है।"],
    ["author", "You wrote this item.", "यह प्रविष्टि आपने लिखी है।"],
    ["earlier_version", "You wrote an earlier version of this item.", "इस प्रविष्टि का एक पिछला संस्करण आपने लिखा है।"],
    ["source_item", "You wrote a version of the item that this item comes from.", "यह प्रविष्टि जिस प्रविष्टि से बनी है, उसका एक संस्करण आपने लिखा है।"],
    ["study_comment", "The study used your comment or your corrected answer.", "अध्ययन ने आपकी टिप्पणी या आपके सुधारे हुए उत्तर का उपयोग किया है।"],
    ["forbidden", "Your role does not permit", "आपकी भूमिका इस क्षेत्र में निर्णय की अनुमति नहीं देती।"],
    ["not_open", "This item is closed.", "यह प्रविष्टि बंद है।"],
    ["a_new_reason", "The server does not permit your decision on this item.", "सर्वर इस प्रविष्टि पर आपके निर्णय की अनुमति नहीं देता।"],
  ])("shows no actions, and tells the reason in two languages: %s", async (reason, text, hindi) => {
    const { api } = open({ [LIST]: { body: [item(1, { can_decide: false, cannot_decide_reason: reason })] } });
    const panel = await detail();
    expect(within(panel).getByText(new RegExp(text))).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    await act(() => i18n.changeLanguage("hi"));
    expect(panel).toHaveTextContent(hindi);
    await userEvent.keyboard("a");
    expect(api.count(decisionPath(1))).toBe(0);
  });

  it("shows the actions if the server permits them, also to the writer of the version", async () => {
    open({ [LIST]: { body: [item(1, { author_id: "u1" })] } });
    expect(await approve()).toBeInTheDocument();
  });

  it("shows the reason of a refusal", async () => {
    open({ [decisionPath(1)]: refusal("source_item") });
    await userEvent.click(await approve());
    expect(await screen.findByRole("alert")).toHaveTextContent("You wrote a version of the item that this item comes from.");
  });

  it("shows no second approve or reject to a user who decided", async () => {
    const approvals = [
      { approver_id: "u1", role: "reviewer", decision: "approve", note: null, at: "2026-12-02T10:00:00Z" },
    ];
    open({ [LIST]: { body: [item(1, { required_approvals: 2, approvals, can_decide: false, cannot_decide_reason: "already_decided" })] } });
    const panel = await detail();
    expect(within(panel).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Add detail" })).toBeInTheDocument();
  });

  it("keeps the note and the focus when a decision fails", async () => {
    open({ [decisionPath(1)]: errorAnswer(500, "server") });
    await detail();
    await userEvent.type(screen.getByLabelText("Note (optional)"), "keep me");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "BG 2.47: The request did not finish.",
    );
    expect(screen.getByLabelText("Note (optional)")).toHaveValue("keep me");
    expect(screen.getByRole("button", { name: "Reject" })).toHaveFocus();
  });

  it("reads the item again when a different person closed it", async () => {
    open({
      [decisionPath(1)]: errorAnswer(409, "not_open"),
      "/api/v1/review/r1": { body: item(1, { status: "rejected" }) },
    });
    await userEvent.click(await approve());
    expect(await screen.findByRole("alert")).toHaveTextContent("A different person closed this item.");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument(),
    );
  });

  it("opens the login page with the item in the return path on 401", async () => {
    const { router } = open({ [decisionPath(2)]: NOT_LOGGED_IN }, "/staff/review?item=r2");
    await detail(2);
    await userEvent.click(await approve());
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(router.state.location.state).toMatchObject({ from: "/staff/review?item=r2" });
  });

  it("filters by state", async () => {
    const { router } = open({
      "/api/v1/review?status=rejected": { body: [item(3, { status: "rejected" })] },
    });
    await detail(1);
    await userEvent.selectOptions(screen.getByLabelText("Show"), "Rejected");
    await detail(3);
    expect(router.state.location.search).toBe("?status=rejected");
  });

  it("opens an item from the URL that is not in the list", async () => {
    open(
      {
        "/api/v1/review/r9": { body: item(9, { status: "approved" }) },
        "/api/v1/passages/p9/versions": { body: [version(1, "approved")] },
      },
      "/staff/review?item=r9",
    );
    await detail(9);
  });

  it("says that there are no items", async () => {
    open({ [LIST]: { body: [] } });
    expect(await screen.findByText("There are no items in this state.")).toBeInTheDocument();
  });

  it("shows an error with a retry when the list does not load", async () => {
    open({ [LIST]: [errorAnswer(500, "x"), errorAnswer(500, "x"), { body: [item(1)] }] });
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await detail(1);
  });
});

describe("ReviewPage keys of a text", () => {
  it("gives a key that has no undefined part for a translation without a verse", () => {
    const translation = (passage: object | null) =>
      item(1, { item_type: "translation", text: { ref: null, language: "en", translator: "A", text: "x", passage } });
    expect(textKey(item(1, { version: 2 }) as ReviewItem)).toBe("r1:2");
    expect(textKey(translation(null) as ReviewItem)).toBe("r1:none");
    expect(textKey(translation({ version: 3 }) as ReviewItem)).toBe("r1:3");
  });

  it("removes the scrolled message when a link opens a different item", async () => {
    Element.prototype.scrollIntoView = () => {};
    vi.stubGlobal("innerHeight", 768);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(() =>
      DOMRect.fromRect({ x: 0, y: 900, width: 300, height: 200 }),
    );
    const { router } = open();
    await detail(1);
    await userEvent.keyboard("a");
    await screen.findByText("The text is now in view. Press the key again to decide.");
    await router.navigate("/staff/review?item=r2");
    await detail(2);
    expect(screen.queryByText("The text is now in view. Press the key again to decide.")).toBeNull();
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  });
});
