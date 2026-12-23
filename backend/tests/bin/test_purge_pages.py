# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A purge removes a line of a page only if the full line belongs to the removed text (K65)."""

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.modules.intake.models import Page
from app.modules.ocr.models import OcrRun
from app.modules.register.models import Edition, SourceFile
from app.modules.texts.importer import import_texts
from app.modules.texts.models import Passage, PassagePage, TextVersion, Translation
from tests.bin.test_bin import delete
from tests.bin.test_bin import purge as bin_purge
from tests.conftest import login_as
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    author,
    expert,
    passage,
    releaser,
    reviewer,
)
from tests.knowledge.test_links import people

SEED = Path(__file__).resolve().parents[2] / "seed" / "gita_full.json"


@pytest.fixture(scope="module")
def gita():
    """The padas and the English translation of each verse."""
    data = json.loads(SEED.read_text(encoding="utf-8"))
    english = {row["ref"]: row["text"] for row in data["translations"]}
    return {row["ref"]: (row["padas"], english[row["ref"]], row) for row in data["passages"]}


@pytest.fixture
def make_page(db, author, passage, gita):
    """Import some verses in a new edition, and make one page with the lines.

    `linked` are the verses that have a link to the page. The first one is the verse to remove.
    """

    def build(refs, lines, linked=None):
        source_id = db.get(Edition, passage.edition_id).source_id
        edition = Edition(source_id=source_id, code=f"P-{uuid.uuid4().hex[:8]}", title="Pages")
        db.add(edition)
        db.flush()
        data = {
            "edition_code": edition.code,
            "area": AREA,
            "passages": [gita[ref][2] for ref in refs],
            "translations": [
                {"ref": ref, "language": "en", "translator": "B", "text": gita[ref][1]}
                for ref in refs
            ],
        }
        ids = import_texts(db, data, author, "developer").item_ids
        file = SourceFile(
            edition_id=edition.id,
            file_name="p.pdf",
            sha256=uuid.uuid4().hex * 2,
            mime="application/pdf",
            size=1,
            storage_path="p.pdf",
        )
        db.add(file)
        db.flush()
        page = Page(
            file_id=file.id,
            number=1,
            image_path="p.png",
            width=1,
            height=1,
            text_layer="\n".join(lines),
            text_source="text_layer",
        )
        db.add(page)
        db.flush()
        db.add_all(
            PassagePage(passage_item_id=ids[ref], page_id=page.id, position=1)
            for ref in (linked or refs)
        )
        db.add(
            OcrRun(
                page_id=page.id,
                slot="a",
                engine="e",
                engine_version="1",
                text="\n".join(lines),
                confidence=1,
                lines=[{"text": line, "confidence": 1, "box": [0, 0, 1, 1]} for line in lines],
            )
        )
        db.add(
            TextVersion(
                item_id=uuid.uuid4(),
                page_id=page.id,
                text="\n".join(lines),
                origin="ocr_a",
                version=1,
                created_by=author.id,
            )
        )
        db.flush()
        row = db.execute(select(Passage).where(Passage.item_id == ids[refs[0]])).scalar_one()
        return row, page

    return build


def purge(db, row, author, people):
    return bin_purge(db, delete(db, row, author).id, row.ref, people[2])


def lines_of(db, page):
    """Give the lines of the page. Each place with the text of the page must agree."""
    db.expire_all()
    ocr = db.execute(select(OcrRun).where(OcrRun.page_id == page.id)).scalar_one()
    version = db.execute(select(TextVersion).where(TextVersion.page_id == page.id)).scalar_one()
    assert page.text_layer == ocr.text == version.text
    lines = page.text_layer.split("\n") if page.text_layer else []
    assert [line["text"] for line in ocr.lines] == lines
    return lines


@pytest.mark.parametrize("linked", [["BG 18.3", "BG 18.5"], ["BG 18.3"]])
def test_a_similar_line_of_a_different_verse_stays(db, author, people, gita, make_page, linked):
    """BG 18.5 has almost the same first line as the second line of BG 18.3."""
    removed, kept = gita["BG 18.3"][0], gita["BG 18.5"][0]
    row, page = make_page(["BG 18.3", "BG 18.5"], [*removed, *kept], linked)
    purge(db, row, author, people)
    assert lines_of(db, page) == kept


def test_a_similar_english_line_of_a_different_verse_stays(db, author, people, gita, make_page):
    removed = [
        "57. He who on every side is without attachments, whatever hap of",
        "fair and foul, who neither likes nor dislikes, of such a one",
        "the understanding is well poised.",
    ]
    kept = [
        "58. When, again, as a tortoise draws in on all sides its limbs, he",
        "withdraws his senses from the objects of sense, then is",
        "his understanding well poised.",
    ]
    row, page = make_page(["BG 2.57", "BG 2.58"], [*removed, *kept])
    purge(db, row, author, people)
    assert lines_of(db, page) == kept


def test_a_line_with_parts_of_two_verses_stays_and_the_result_reports_it(
    db, author, people, gita, make_page
):
    both = "the understanding is well poised. 58. When, again, as a tortoise"
    # The largest part of this line is from the removed verse.
    almost = "one the understanding is well poised. When, again,"
    lines = ["fair and foul, who neither likes nor dislikes, of such a", both, almost]
    row, page = make_page(["BG 2.57", "BG 2.58"], lines)
    done = purge(db, row, author, people)
    assert lines_of(db, page) == [both, almost]
    assert done.unclear == sorted([both, almost])


def test_a_line_with_one_word_of_the_next_verse_stays(db, author, people, gita, make_page):
    """The OCR also lost a letter of the removed verse. The next verse starts with "I"."""
    line = "become the delicious Sma I nourish all plants. 14. I,"
    row, page = make_page(["BG 15.13", "BG 15.14"], [line])
    done = purge(db, row, author, people)
    assert (lines_of(db, page), done.unclear) == ([line], [line])


def test_a_line_with_other_words_stays(db, author, people, gita, make_page):
    """The database does not have the text of a printed note. So no other passage agrees."""
    note = "fair and foul, who neither likes nor dislikes (see p. 5)"
    row, page = make_page(["BG 2.57"], ["fair and foul, who neither likes nor dislikes", note])
    done = purge(db, row, author, people)
    assert (lines_of(db, page), done.unclear) == ([note], [note])


def test_a_speaker_line_stays(db, author, people, gita, make_page):
    verse, english = gita["BG 3.3"][:2]
    speakers = [verse[0], "The Blessed Lord said:"]
    row, page = make_page(["BG 3.3"], [*verse, "The Blessed Lord said:"])
    done = purge(db, row, author, people)
    assert lines_of(db, page) == speakers
    assert done.unclear == sorted(speakers)


def test_a_full_copy_with_ocr_errors_goes_away(db, author, people, gita, make_page):
    kept = gita["BG 18.5"][0]
    copies = [
        "त्याज्य दोषवदित्येके कर्म प्राहुर्मनीषिण: ।",
        "यज्ञदानतप:कर्म न त्याज्यमिति चापर ॥३॥",
        " ".join(gita["BG 18.3"][0]),
        "“Action should be relinquished as an evil,” dec1are some thoughtful men;",
    ]
    row, page = make_page(["BG 18.3", "BG 18.5"], [*copies, *kept])
    done = purge(db, row, author, people)
    assert lines_of(db, page) == kept
    assert not set(copies) & set(done.unclear)


def test_the_purge_of_a_translation_keeps_an_equal_line(db, author, people, gita, make_page):
    """A second translator has the same words. The line is possibly from that translation."""
    line = "fair and foul, who neither likes nor dislikes, of such a one"
    row, page = make_page(["BG 2.57"], [line, *gita["BG 2.57"][0]])
    first = db.execute(select(Translation).where(Translation.passage_item_id == row.item_id))
    first = first.scalar_one()
    data = {
        "edition_code": db.get(Edition, row.edition_id).code,
        "area": AREA,
        "translations": [
            {"ref": "BG 2.57", "language": "en", "translator": "C", "text": f"He is {line}."}
        ],
    }
    import_texts(db, data, author, "developer")
    removed = delete(db, first, author, "translation")
    done = bin_purge(db, removed.id, "BG 2.57", people[2])
    assert lines_of(db, page) == [line, *gita["BG 2.57"][0]]
    assert done.unclear == [line]


def test_the_superadmin_reads_the_lines_before_the_purge(
    client, db, author, people, gita, make_page
):
    removed, kept = gita["BG 18.3"][0], gita["BG 18.5"][0]
    both = f"{removed[1]} {kept[0]}"
    row, page = make_page(["BG 18.3", "BG 18.5"], [*removed, both, *kept])
    item = delete(db, row, author)
    url = f"/api/v1/bin/{item.id}/purge-lines"
    login_as(client, author)
    assert client.get(url).status_code == 403
    headers = login_as(client, people[2])
    shown = client.get(url)
    assert shown.status_code == 200, shown.text
    assert shown.json()["removed"] == sorted(removed)
    assert both in shown.json()["unclear"]
    assert len(shown.json()["token"]) == 64
    # Nothing changed.
    assert lines_of(db, page) == [*removed, both, *kept]
    body = {"confirm_code": row.ref, "lines_token": shown.json()["token"]}
    done = client.post(f"/api/v1/bin/{item.id}/purge", json=body, headers=headers).json()
    assert done["unclear"] == shown.json()["unclear"]
    assert done["removed_lines"] == len(removed)
    assert lines_of(db, page) == [both, *kept]
    assert client.get(url).status_code == 409


# The token of the lines (Ruling K79)


def purge_call(client, item, user):
    """Give a function that reads the lines, and a function that sends the purge."""
    headers = login_as(client, user)
    url = f"/api/v1/bin/{item.id}/purge"

    def read():
        return client.get(f"{url}-lines").json().get("token")

    def send(**body):
        found = client.post(url, json={"confirm_code": item.ref, **body}, headers=headers)
        return found.status_code, found.json().get("error", {}).get("code")

    return read, send


def test_a_purge_needs_the_token_of_the_lines(client, db, author, people, gita, make_page):
    row, page = make_page(["BG 18.3"], gita["BG 18.3"][0])
    _, send = purge_call(client, delete(db, row, author), people[2])
    assert send()[0] == 422
    assert send(lines_token="x") == (409, "purge_changed")
    assert lines_of(db, page) == gita["BG 18.3"][0]


def test_a_purge_stops_after_a_change_of_a_page(client, db, author, people, gita, make_page):
    lines = gita["BG 18.3"][0]
    row, page = make_page(["BG 18.3"], lines)
    read, send = purge_call(client, delete(db, row, author), people[2])
    token = read()
    more = "त्याज्य दोषवदित्येके कर्म प्राहुर्मनीषिण: ।"
    page.text_layer = "\n".join([*lines, more])
    db.flush()
    assert send(lines_token=token) == (409, "purge_changed")
    db.expire_all()
    assert (page.text_layer.split("\n"), row.status) == ([*lines, more], "deleted")
    assert send(lines_token=read()) == (200, None)
    db.expire_all()
    assert (page.text_layer, row.status) == ("", "purged")


def test_a_purge_stops_after_a_change_of_a_near_verse(client, db, author, people, gita, make_page):
    """BG 2.58 and BG 2.68 have the same second line. Without BG 2.68, the line is clear."""
    lines = gita["BG 2.58"][0]
    row, page = make_page(["BG 2.58", "BG 2.68"], lines, ["BG 2.58"])
    read, send = purge_call(client, delete(db, row, author), people[2])
    token = read()
    near = db.execute(
        select(Passage).where(Passage.edition_id == row.edition_id, Passage.ref == "BG 2.68")
    ).scalar_one()
    purge(db, near, author, people)
    assert send(lines_token=token) == (409, "purge_changed")
    assert lines_of(db, page) == lines
    assert send(lines_token=read()) == (200, None)
    assert lines_of(db, page) == []
