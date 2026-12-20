import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import {
  errorAnswer,
  heading,
  ME,
  renderAt,
  sentJson,
  stubApi,
  stubUpload,
  withRoles,
  type Answer,
} from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const SOURCES = "/api/v1/sources";
const EDITIONS = "/api/v1/editions";
const NONE = "Not stated";

const source = (id: string, changes: object = {}) => ({
  id,
  code: "BG",
  title_en: "Bhagavad Gita",
  title_iast: "Bhagavad Gītā",
  title_dev: "भगवद्गीता",
  title_hi: NONE,
  aliases: ["Gita"],
  author: "Vyasa",
  tradition_tags: ["itihasa"],
  period: "ancient",
  language: "Sanskrit",
  script: "Devanagari",
  area: "gita_yoga",
  ...changes,
});
const edition = (id: string, changes: object = {}) => ({
  id,
  source_id: "s1",
  code: "BG-GP",
  title: "Gita Press edition",
  editor: NONE,
  publisher: "Gita Press",
  year: null,
  rights_status: "public_domain",
  show_page_images: false,
  licence_note: NONE,
  ...changes,
});

function open(answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: withRoles("developer"),
    [SOURCES]: { body: [source("s1")] },
    [EDITIONS]: { body: [edition("e1")] },
    ...answers,
  });
  return { api, router: renderAt("/staff/register") };
}

const table = (name: string) => screen.findByRole("table", { name });
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

describe("RegisterPage tables", () => {
  it("shows the sources and the editions", async () => {
    open();
    const sources = await table("Sources");
    expect(within(sources).getByText("भगवद्गीता")).toHaveAttribute("lang", "sa");
    expect(sources).toHaveTextContent("Gita and Yoga");
    const [, first] = within(await table("Editions")).getAllByRole("row");
    expect(first).toHaveTextContent("BG-GP");
    expect(first).toHaveTextContent("Public domain");
    // The year and the editor have no value.
    expect(within(first).getAllByText("Not stated")).toHaveLength(2);
  });

  it("shows the missing value in Hindi", async () => {
    await i18n.changeLanguage("hi");
    open();
    await waitFor(() => expect(screen.getAllByRole("table")).toHaveLength(2));
    expect(screen.queryByText("Not stated")).not.toBeInTheDocument();
  });

  it("shows no forms to a reviewer", async () => {
    open({ me: { body: ME } });
    await table("Sources");
    expect(screen.queryByText("Add a source")).not.toBeInTheDocument();
    expect(screen.queryByText("Add an edition")).not.toBeInTheDocument();
    expect(screen.queryByText("Upload a file")).not.toBeInTheDocument();
  });

  it("says when the lists are empty", async () => {
    open({ [SOURCES]: { body: [] }, [EDITIONS]: { body: [] } });
    expect(await screen.findByText("There are no sources yet.")).toBeInTheDocument();
    expect(await screen.findByText("There are no editions yet.")).toBeInTheDocument();
  });

  it("shows the editions when the sources do not load", async () => {
    open({ [SOURCES]: [errorAnswer(500, "x"), errorAnswer(500, "x"), { body: [source("s1")] }] });
    expect(await screen.findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(await table("Editions")).toBeInTheDocument();
    expect(await heading("Register")).toHaveFocus();
    await click("Try again");
    expect(await table("Sources")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Sources" })).toHaveFocus();
  });
});

describe("RegisterPage forms", () => {
  async function fillSource() {
    await userEvent.click(await screen.findByText("Add a source"));
    const form = screen.getByRole("form", { name: "Add a source" });
    await userEvent.type(within(form).getByLabelText("Code"), " YS ");
    await userEvent.type(within(form).getByLabelText("Title in English"), "Yoga Sutra");
    await userEvent.type(within(form).getByLabelText(/^Other names/), "Yoga Sutras, YS ,");
    await userEvent.selectOptions(within(form).getByLabelText("Period"), "Ancient");
    await userEvent.selectOptions(within(form).getByLabelText("Area"), "Gita and Yoga");
    await userEvent.click(within(form).getByLabelText("Darshana"));
    return form;
  }

  it("creates a source, and leaves out the empty fields", async () => {
    const { api } = open({
      [`POST ${SOURCES}`]: { status: 201, body: source("s2", { code: "YS", title_en: "Yoga Sutra" }) },
    });
    const form = await fillSource();
    await click("Add source");
    expect(await screen.findByText("YS is in the register.")).toBeInTheDocument();
    expect(sentJson(api, `POST ${SOURCES}`)).toEqual({
      code: "YS",
      title_en: "Yoga Sutra",
      aliases: ["Yoga Sutras", "YS"],
      tradition_tags: ["darshana"],
      period: "ancient",
      area: "gita_yoga",
    });
    expect(await table("Sources")).toHaveTextContent("Yoga Sutra");
    expect(within(form).getByLabelText("Code")).toHaveValue("");
  });

  it("keeps the entries when the code is in use", async () => {
    open({ [`POST ${SOURCES}`]: errorAnswer(409, "code_exists") });
    const form = await fillSource();
    await click("Add source");
    expect(await screen.findByRole("alert")).toHaveTextContent("This code is in use.");
    expect(within(form).getByLabelText("Title in English")).toHaveValue("Yoga Sutra");
  });

  it("creates an edition", async () => {
    const { api } = open({
      [`POST ${EDITIONS}`]: { status: 201, body: edition("e2", { code: "BG-2", year: 1923 }) },
    });
    await table("Sources");
    await userEvent.click(await screen.findByText("Add an edition"));
    const form = screen.getByRole("form", { name: "Add an edition" });
    await userEvent.selectOptions(within(form).getByLabelText("Source"), "BG: Bhagavad Gita");
    await userEvent.type(within(form).getByLabelText("Code"), "BG-2");
    await userEvent.type(within(form).getByLabelText("Title"), "Second");
    await userEvent.type(within(form).getByLabelText("Year (optional)"), "1923");
    await userEvent.selectOptions(within(form).getByLabelText("Rights"), "Licensed");
    await userEvent.click(within(form).getByLabelText("Show the page images"));
    await click("Add edition");
    expect(await screen.findByText("BG-2 is in the register.")).toBeInTheDocument();
    expect(sentJson(api, `POST ${EDITIONS}`)).toEqual({
      source_id: "s1",
      code: "BG-2",
      title: "Second",
      year: 1923,
      rights_status: "licensed",
      show_page_images: true,
    });
    expect(await table("Editions")).toHaveTextContent("1923");
  });
});

describe("RegisterPage upload", () => {
  const pdf = (name = "gita.pdf", type = "application/pdf") => new File(["%PDF-1"], name, { type });

  async function startUpload(file = pdf(), answers: Record<string, Answer | Answer[]> = {}) {
    const uploads = stubUpload();
    const { api, router } = open(answers);
    await table("Editions");
    await userEvent.click(screen.getByText("Upload a file"));
    const form = screen.getByRole("form", { name: "Upload a file" });
    await userEvent.selectOptions(within(form).getByLabelText("Edition"), "BG-GP: Gita Press edition");
    fireEvent.change(within(form).getByLabelText(/^File/), { target: { files: [file] } });
    await click("Upload");
    return { uploads, api, router };
  }

  it("sends the file with the CSRF token, and shows the progress", async () => {
    const { uploads } = await startUpload();
    const [upload] = uploads;
    expect(upload.method).toBe("POST");
    expect(upload.url).toBe("/api/v1/editions/e1/files");
    expect(upload.withCredentials).toBe(true);
    expect(upload.headers.get("X-CSRF-Token")).toBe("csrf-1");
    expect(upload.headers.has("Content-Type")).toBe(false);
    expect((upload.body!.get("file") as File).name).toBe("gita.pdf");
    upload.progress(25, 100);
    expect(screen.getByRole("progressbar")).toHaveAttribute("value", "25");
    expect(screen.getByText("25%")).toBeInTheDocument();
    upload.progress(100, 100);
    expect(screen.getByText("The server is checking the file…")).toBeInTheDocument();
    await upload.answer(201, { id: "f1", edition_id: "e1", file_name: "gita.pdf", sha256: "a", mime: "x", size: 6 });
    expect(await screen.findByText("gita.pdf is in the register.")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("sends one request for a double click", async () => {
    const { uploads } = await startUpload();
    await click("Uploading…");
    expect(uploads).toHaveLength(1);
  });

  it("stops the upload with the Cancel button, and keeps the file", async () => {
    const { uploads } = await startUpload();
    expect(uploads[0].aborted).toBe(false);
    await click("Cancel the upload");
    expect(uploads[0].aborted).toBe(true);
    expect(await screen.findByText(/You stopped the upload/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload" })).toHaveFocus();
    await click("Upload");
    expect(uploads).toHaveLength(2);
    expect(screen.queryByText(/You stopped the upload/)).not.toBeInTheDocument();
  });

  it("stops the upload when the user leaves the page", async () => {
    const { uploads } = await startUpload();
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    await heading("Review");
    expect(uploads[0].aborted).toBe(true);
  });

  it("links to the first file when the file is a duplicate", async () => {
    const { uploads, router } = await startUpload(pdf(), {
      "/api/v1/audit?limit=100&target_type=file&target_id=f0": { body: [] },
    });
    await uploads[0].answer(409, {
      error: { code: "duplicate_file", message: "x" },
      existing_file_id: "f0",
    });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This file is already in the register",
    );
    await userEvent.click(screen.getByRole("link", { name: "Show the record of the first file" }));
    await heading("Audit");
    expect(router.state.location.pathname + router.state.location.search).toBe(
      "/staff/audit?target_type=file&target_id=f0",
    );
  });

  it.each([
    [413, "file_too_large", "The file is larger than 200 MB."],
    [415, "unsupported_type", "The server does not accept this file type."],
    [500, "x", "The request did not finish."],
  ])("explains %s %s", async (status, code, text) => {
    const { uploads } = await startUpload();
    await uploads[0].answer(status, { error: { code, message: "x" } });
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("button", { name: "Upload" })).toHaveFocus();
  });

  it("explains a 413 that is not from the application", async () => {
    const { uploads } = await startUpload();
    await uploads[0].answer(413, "<html>Too large</html>");
    expect(await screen.findByRole("alert")).toHaveTextContent("The file is larger than 200 MB.");
  });

  it("does not send a file that is too large", async () => {
    const big = pdf();
    Object.defineProperty(big, "size", { value: 200 * 1024 * 1024 + 1 });
    const { uploads } = await startUpload(big);
    expect(screen.getByRole("alert")).toHaveTextContent("The file is larger than 200 MB.");
    expect(uploads).toHaveLength(0);
  });

  it("sends an XML file with the type that the server accepts", async () => {
    const { uploads } = await startUpload(pdf("gita.xml", "text/xml"));
    const sent = uploads[0].body!.get("file") as File;
    expect([sent.name, sent.type]).toEqual(["gita.xml", "application/xml"]);
  });

  it("shows the connection message when the network fails", async () => {
    const { uploads } = await startUpload();
    await uploads[0].fail();
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not connect.");
  });

  it("opens the login page on 401", async () => {
    const { uploads, router } = await startUpload();
    await uploads[0].answer(401, { error: { code: "not_authenticated", message: "x" } });
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(router.state.location.state).toEqual({ from: "/staff/register", reason: "required" });
  });

  it("opens the TOTP page on totp_required", async () => {
    const { uploads, router } = await startUpload(pdf(), {
      me: [
        withRoles("developer"),
        withRoles("developer"),
        { body: { ...ME, totp_passed: false } },
      ],
    });
    await uploads[0].answer(403, { error: { code: "totp_required", message: "x" } });
    await waitFor(() => expect(router.state.location.pathname).toBe("/staff/totp"));
  });

  it("reads the session again on csrf, and does not send the file again", async () => {
    const { uploads } = await startUpload(pdf(), {
      me: [
        withRoles("developer"),
        withRoles("developer"),
        { body: { ...ME, roles: [{ role: "developer", area: "mathematics" }], csrf_token: "csrf-2" } },
      ],
    });
    await uploads[0].answer(403, { error: { code: "csrf", message: "x" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Your session changed.");
    expect(uploads).toHaveLength(1);
    await click("Upload");
    expect(uploads[1].headers.get("X-CSRF-Token")).toBe("csrf-2");
  });
});

describe("RegisterPage files of an edition", () => {
  const file = (id: string, changes: object = {}) => ({
    id,
    edition_id: "e1",
    file_name: "gita.pdf",
    sha256: "ab".repeat(32),
    mime: "application/pdf",
    size: 2_500_000,
    created_at: "2026-12-05T10:00:00Z",
    ...changes,
  });
  const FILES = "/api/v1/editions/e1/files";
  const choose = () =>
    userEvent.selectOptions(screen.getByLabelText("Edition to show"), "BG-GP: Gita Press edition");

  it("shows the files of the edition that the user selects", async () => {
    const { api } = open({ [FILES]: { body: [file("f1"), file("f2", { file_name: "gita.txt", mime: "text/plain", size: 800 })] } });
    await table("Editions");
    expect(api.count(FILES)).toBe(0);
    await choose();
    const files = await table("Files of the edition");
    const [, first, second] = within(files).getAllByRole("row");
    expect(first).toHaveTextContent("gita.pdf");
    expect(first).toHaveTextContent("application/pdf");
    expect(first).toHaveTextContent("2.4 MB");
    expect(first).toHaveTextContent("ab".repeat(32));
    expect(first).toHaveTextContent("Dec 5, 2026");
    expect(second).toHaveTextContent("800 byte");
  });

  it("says when the edition has no files", async () => {
    open({ [FILES]: { body: [] } });
    await table("Editions");
    await choose();
    expect(await screen.findByText("This edition has no files yet.")).toBeInTheDocument();
  });

  it("shows the files to a reviewer", async () => {
    open({ me: { body: ME }, [FILES]: { body: [file("f1")] } });
    await table("Editions");
    await choose();
    expect(await table("Files of the edition")).toBeInTheDocument();
  });

  it("reads the files again after an upload to the same edition", async () => {
    const uploads = stubUpload();
    const { api } = open({ [FILES]: [{ body: [] }, { body: [file("f1")] }] });
    await table("Editions");
    await choose();
    await screen.findByText("This edition has no files yet.");
    await userEvent.click(screen.getByText("Upload a file"));
    const form = screen.getByRole("form", { name: "Upload a file" });
    await userEvent.selectOptions(within(form).getByLabelText("Edition"), "BG-GP: Gita Press edition");
    fireEvent.change(within(form).getByLabelText(/^File/), {
      target: { files: [new File(["%PDF-1"], "gita.pdf", { type: "application/pdf" })] },
    });
    await click("Upload");
    await uploads[0].answer(201, file("f1"));
    expect(await table("Files of the edition")).toHaveTextContent("gita.pdf");
    expect(api.count(FILES)).toBe(2);
  });
});
