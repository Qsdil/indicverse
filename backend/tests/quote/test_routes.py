import json
import socket
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, select, text
from starlette.requests import Request

from app.config import get_settings
from app.modules.intake.models import Page
from app.modules.quote import ratelimit
from app.modules.quote.ratelimit import check_rate, client_key
from app.modules.quote.routes import _nameboard, build_response
from app.modules.quote.service import check_quote
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.search.embed import FakeEmbedder, get_embedder
from app.modules.search.normalize import text_key
from app.modules.texts.models import Passage, PassagePage, Translation
from app.modules.users.service import create_api_key
from tests.conftest import TEST_PASSWORD, login_as, make_user, publish_fixture

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
BG_2_47 = "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन । मा कर्मफलहेतुर्भूर् मा ते सङ्गोऽस्त्वकर्मणि ॥"
URL = "/api/v1/quote/check"

pytestmark = pytest.mark.usefixtures("fixed_window")

# Each response body of this file. The last test reads this list.
BODIES: list[str] = []


@pytest.fixture
def published(db):
    publish_fixture(db, FIXTURE)


@pytest.fixture(autouse=True)
def fake_embedder(client):
    client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()


def post(client, body, headers=None):
    response = client.post(URL, json=body, headers=headers)
    BODIES.append(response.text)
    return response


def request_with(client_host, forwarded=None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": (client_host, 1234)})


def test_check_found_shape(client, db, published):
    response = post(client, {"text": BG_2_47, "ui_language": "en"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "verdict",
        "input_script",
        "editions_searched",
        "results",
        "input_too_short",
        "parts",
        "compared_text",
        "semantic_skipped",
    }
    assert body["semantic_skipped"] is False
    assert (body["parts"], body["compared_text"]) == ([], None)
    assert body["verdict"] == "found"
    assert body["input_script"] == "devanagari"
    assert body["input_too_short"] is False
    assert body["editions_searched"] == [
        {"code": "BG-SAMPLE", "title": "Bhagavad Gita sample", "year": None}
    ]
    result = body["results"][0]
    assert set(result) == {
        "ref",
        "match_kind",
        "score",
        "nameboard",
        "edition",
        "padas",
        "comparison",
        "translation",
        "credits",
        "page_images",
        "page_numbers",
        "is_part",
        "typed_ref",
        "matched_language",
    }
    assert result["matched_language"] is None
    assert (result["is_part"], result["typed_ref"]) == (False, None)
    assert result["ref"] == "BG 2.47"
    assert result["match_kind"] == "exact"
    assert result["nameboard"] == {
        "dev": "भगवद्गीता २.४७",
        "iast": "Bhagavadgītā 2.47",
        "en": "Bhagavad Gita 2.47",
        "hi": "भगवद्गीता २.४७",
    }
    assert result["edition"] == {"code": "BG-SAMPLE", "title": "Bhagavad Gita sample", "year": None}
    assert len(result["padas"]) == 4
    assert set(result["comparison"][0]) == {"pada_index", "stored", "user"}
    assert set(result["comparison"][0]["stored"][0]) == {"text", "same"}
    assert result["translation"]["language"] == "en"
    assert set(result["translation"]) == {"text", "translator", "language"}
    assert result["credits"]["edition"] == "Bhagavad Gita sample"
    assert result["credits"]["approver"] == "Test reviewer"
    assert result["credits"]["version"] == 1
    assert result["credits"]["translator"] == result["translation"]["translator"]
    assert (result["page_images"], result["page_numbers"]) == ([], [])


def test_the_nameboard_of_a_passage_without_numbers_shows_the_source_code_once():
    source = Source(
        code="BG",
        title_en="Bhagavad Gita",
        title_iast="Bhagavadgītā",
        title_dev="भगवद्गीता",
        title_hi="भगवद्गीता",
    )
    passage = Passage(ref="BG opening", chapter=None, verse=None)
    assert _nameboard(source, passage) == {
        "dev": "भगवद्गीता opening",
        "iast": "Bhagavadgītā opening",
        "en": "Bhagavad Gita opening",
        "hi": "भगवद्गीता opening",
    }


def test_translation_falls_back_to_english(client, db, published):
    body = post(client, {"text": BG_2_47, "ui_language": "hi"}).json()
    assert body["results"][0]["translation"]["language"] == "en"


def add_page_images(db, folder, *refs, numbers=(7,)):
    """Give the passages some pages of their edition. The edition permits the images."""
    passages = [db.execute(select(Passage).where(Passage.ref == ref)).scalar_one() for ref in refs]
    edition = db.get(Edition, passages[0].edition_id)
    edition.show_page_images = True
    file = SourceFile(
        edition_id=edition.id,
        file_name="a.pdf",
        sha256="a" * 64,
        mime="application/pdf",
        size=1,
        storage_path="aa/a",
    )
    db.add(file)
    db.flush()
    pages = []
    for number in numbers:
        (folder / f"{number}.png").write_bytes(b"\x89PNG")
        page = Page(
            file_id=file.id,
            number=number,
            image_path=f"{number}.png",
            width=1,
            height=1,
            text_source="ocr",
        )
        db.add(page)
        db.flush()
        pages.append(page)
        for passage in passages:
            db.add(
                PassagePage(passage_item_id=passage.item_id, page_id=page.id, position=len(pages))
            )
    db.flush()
    return pages


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    return tmp_path


def test_a_result_gives_its_public_page_images(client, db, storage):
    pages = []
    publish_fixture(
        db, FIXTURE, lambda: pages.extend(add_page_images(db, storage, "BG 2.47", numbers=(12, 13)))
    )
    checked = post(client, {"text": BG_2_47}).json()["results"][0]
    by_reference = client.get("/api/v1/passages/public/BG/2/47").json()["results"][0]
    urls = [f"/api/v1/public/page-images/{page.id}" for page in pages]
    for result in (checked, by_reference):
        assert (result["page_images"], result["page_numbers"]) == (urls, [12, 13])
    assert client.get(urls[0]).status_code == 200


def test_the_response_does_not_need_queries_for_each_result(client, db, storage):
    """m79: a paste can have many parts, and each one can have some results."""
    verses = json.loads(FIXTURE.read_text(encoding="utf-8"))["passages"]
    values = [" ".join(verse["padas"]) for verse in verses]
    assert len(values) == 3
    refs = [verse["ref"] for verse in verses]
    publish_fixture(db, FIXTURE, lambda: add_page_images(db, storage, *refs))
    connection = db.connection()

    def count_of(value, ui_language):
        result = check_quote(db, value, FakeEmbedder())
        statements = []

        def note(conn, cursor, statement, *rest):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", note)
        try:
            body = build_response(db, result, ui_language)
        finally:
            event.remove(connection, "before_cursor_execute", note)
        found = [*body["results"], *(one for part in body["parts"] for one in part["results"])]
        assert {one["translation"]["language"] for one in found} == {"en"}
        assert {one["credits"]["approver"] for one in found} == {"Test reviewer"}
        assert {tuple(one["page_numbers"]) for one in found} == {(7,)}
        return len(found), len(statements)

    # The editions with their sources, the translations, the approvers, the pages, and the releases.
    assert count_of(values[0], "hi") == (1, 5)
    assert count_of("\n\n".join(values), "hi") == (3, 5)


def test_the_language_of_the_matched_translation(client, db, published):
    """m117: the page can show a translation in a different language."""
    row = db.execute(
        select(Translation).where(Translation.text.contains("sentence one"))
    ).scalar_one()
    hindi = "तेरा अधिकार केवल कर्म करने में है, उसके फल में कभी नहीं"
    row.language, row.text, row.key_norm = "hi", hindi, text_key(hindi)
    db.flush()
    result = post(client, {"text": hindi, "ui_language": "en"}).json()["results"][0]
    assert (result["match_kind"], result["matched_language"]) == ("translation", "hi")
    assert result["translation"] is None


def test_the_compared_text_is_in_the_response(client, db, published):
    body = post(client, {"text": "abcकर्मण्येवाधिकारस्ते मा फलेषु कदाचन"}).json()
    assert body["compared_text"] == "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"


def test_input_too_short_flag(client, db, published):
    body = post(client, {"text": "कर्म"}).json()
    assert body["verdict"] == "not_found"
    assert body["input_too_short"] is True


@pytest.mark.parametrize("value", ["", "   ", "x" * 1001])
def test_input_validation(client, db, value):
    response = post(client, {"text": value})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_text"


def test_trimmed_text_of_1000_chars_is_valid(client, db):
    response = post(client, {"text": "  " + "x" * 1000 + "  "})
    assert response.status_code == 200


def test_ui_language_is_checked(client, db):
    response = post(client, {"text": "abc", "ui_language": "fr"})
    assert response.status_code == 422


def test_unreleased_passage_not_returned(client, db):
    from app.modules.register.models import Edition, Source
    from app.modules.review.models import ReviewItem
    from app.modules.review.service import decide
    from app.modules.texts.importer import import_texts

    source = Source(
        code="BG",
        title_en="Bhagavad Gita",
        title_dev="भगवद्गीता",
        period="ancient",
        area="gita_yoga",
    )
    db.add(source)
    db.flush()
    db.add(Edition(source_id=source.id, code="BG-SAMPLE", title="Sample"))
    db.flush()
    developer = make_user(db, "developer", totp=True)
    reviewer = make_user(db, "reviewer", area="gita_yoga", totp=True)
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    import_texts(db, data, developer, "developer")
    items = db.execute(select(ReviewItem).where(ReviewItem.author_id == developer.id)).scalars()
    for item in list(items):
        decide(db, item.id, reviewer, "approve", None)
    body = post(client, {"text": BG_2_47}).json()
    assert body["verdict"] == "not_found"
    assert body["results"] == []


LINE_2_48 = "योगस्थः कुरु कर्माणि सङ्गं त्यक्त्वा धनंजय"


def test_a_mixed_paste_has_one_item_for_each_part(client, db, published):
    body = post(client, {"text": f"{BG_2_47}\nBe the change (BG 2.48)"}).json()
    assert (body["verdict"], body["results"], body["input_too_short"]) == ("close_match", [], False)
    assert [set(part) for part in body["parts"]] == [
        {"text", "verdict", "input_script", "input_too_short", "results", "compared_text"}
    ] * 2
    first, second = body["parts"]
    assert (first["text"], first["verdict"], first["input_script"]) == (
        BG_2_47,
        "found",
        "devanagari",
    )
    assert first["results"][0]["ref"] == "BG 2.47"
    assert (second["text"], second["verdict"]) == ("Be the change (BG 2.48)", "not_found")
    assert second["results"] == []


def test_a_wrong_reference_is_in_the_result(client, db, published):
    body = post(client, {"text": f"{BG_2_47} (BG 12.5)"}).json()
    assert body["verdict"] == "found"
    assert body["results"][0]["typed_ref"] == "BG 12.5"


def _consent_rows(db):
    return db.execute(
        text("SELECT query, ui_language, verdict, refs FROM personal.consented_answers")
    ).all()


def test_consent_stores_row_without_ip(client, db, published):
    post(client, {"text": "  " + BG_2_47 + "  ", "ui_language": "hi", "consent": True})
    rows = _consent_rows(db)
    assert len(rows) == 1
    assert rows[0].query == BG_2_47
    assert rows[0].ui_language == "hi"
    assert rows[0].verdict == "found"
    assert rows[0].refs == ["BG 2.47"]
    columns = {
        row[0]
        for row in db.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'personal' AND table_name = 'consented_answers'"
            )
        )
    }
    assert columns == {"id", "at", "query", "ui_language", "verdict", "refs"}


def test_consent_stores_the_references_of_all_parts(client, db):
    publish_fixture(db, FIXTURE.parents[2] / "seed" / "gita_sample.json")
    value = f"{BG_2_47}\nhello to all\n{LINE_2_48}\n\n{BG_2_47}"
    post(client, {"text": value, "consent": True})
    row = _consent_rows(db)[0]
    assert (row.query, row.verdict, row.refs) == (value, "close_match", ["BG 2.47", "BG 2.48"])


def test_no_consent_no_row(client, db, published):
    post(client, {"text": BG_2_47})
    post(client, {"text": BG_2_47, "consent": False})
    assert _consent_rows(db) == []


def test_rate_limit(client, db, published):
    for _ in range(30):
        assert post(client, {"text": "abc"}).status_code == 200
    response = post(client, {"text": "abc"})
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(response.headers["Retry-After"]) <= 60


def test_an_invalid_request_is_not_counted(client, db, published):
    """m77: 30 requests with 422 leave the whole limit for the valid requests."""
    for _ in range(30):
        assert post(client, {"text": ""}).status_code == 422
    for _ in range(30):
        assert post(client, {"text": "abc"}).status_code == 200
    assert post(client, {"text": "abc"}).status_code == 429


def test_a_refused_request_stores_no_consent_row(client, db, published):
    """m81: a 422 answer and a 429 answer write no row, also with consent."""
    assert post(client, {"text": "", "consent": True}).status_code == 422
    for _ in range(30):
        assert post(client, {"text": "abc"}).status_code == 200
    assert post(client, {"text": BG_2_47, "consent": True}).status_code == 429
    assert _consent_rows(db) == []


def test_api_key_has_own_limit(client, db):
    admin = make_user(db, "superadmin", totp=True)
    _, key = create_api_key(db, actor=admin, name="test", reason=None)
    for _ in range(31):
        assert post(client, {"text": "abc"}, {"X-API-Key": key}).status_code == 200
    # The key limit is separate from the client limit.
    assert post(client, {"text": "abc"}).status_code == 200


def test_api_key_limit_is_120(client, db):
    admin = make_user(db, "superadmin", totp=True)
    row, key = create_api_key(db, actor=admin, name="test", reason=None)
    for _ in range(120):
        assert check_rate(f"quote:apikey:{row.id}", limit=120)
    response = post(client, {"text": "abc"}, {"X-API-Key": key})
    assert response.status_code == 429


def test_invalid_api_key(client, db):
    response = post(client, {"text": "abc"}, {"X-API-Key": "jg_abcdefgh_wrong"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


def test_invalid_api_keys_use_the_limit_of_the_client(client, db):
    """Without a count, a client can send an unlimited number of keys to the database."""
    wrong = {"X-API-Key": "jg_abcdefgh_wrong"}
    for _ in range(30):
        assert post(client, {"text": "abc"}, wrong).status_code == 401
    limited = post(client, {"text": "abc"}, wrong)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert post(client, {"text": "abc"}).status_code == 429
    # A correct key has its own limit.
    _, key = create_api_key(
        db, actor=make_user(db, "superadmin", totp=True), name="test", reason=None
    )
    assert post(client, {"text": "abc"}, {"X-API-Key": key}).status_code == 200


def test_public_passage_route(client, db, published):
    response = client.get("/api/v1/passages/public/BG/2/47")
    BODIES.append(response.text)
    assert response.status_code == 200
    body = response.json()
    assert body["verdict"] == "found"
    assert len(body["results"]) == 1
    assert body["results"][0]["ref"] == "BG 2.47"
    assert body["results"][0]["match_kind"] == "reference"
    assert body["results"][0]["score"] == 100
    assert body["results"][0]["credits"]["approver"] == "Test reviewer"


def test_public_passage_not_found(client, db, published):
    for path in ("BG/2/999", "XX/2/47"):
        response = client.get(f"/api/v1/passages/public/{path}")
        BODIES.append(response.text)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


def test_public_passage_is_rate_limited(client, db, published):
    for _ in range(30):
        assert client.get("/api/v1/passages/public/BG/2/47").status_code == 200
    response = client.get("/api/v1/passages/public/BG/2/47")
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_login_is_rate_limited(client, db):
    user = make_user(db, "reader")
    # A different email each time: this limit is for the client, not for the user.
    for number in range(10):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": f"nobody-{number}@example.org", "password": "wrong-password"},
        )
        assert response.status_code == 401
    response = client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": TEST_PASSWORD}
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert "Retry-After" in response.headers


def test_the_login_limit_uses_the_ipv6_network(client, db):
    """One client can use each address of its /64 network."""

    def status(address):
        one = TestClient(client.app, client=(address, 1234))
        body = {"email": f"{address}@example.org", "password": "wrong-password"}
        return one.post("/api/v1/auth/login", json=body).status_code

    assert [status(f"2001:db8:0:1::{number}") for number in range(1, 12)] == [401] * 10 + [429]
    assert status("2001:db8:0:2::1") == 401


def test_login_works_under_limit(client, db):
    user = make_user(db, "reader")
    assert login_as(client, user)


def test_check_rate_counts_and_stops():
    assert [check_rate("t:one", limit=3) for _ in range(5)] == [True, True, True, False, False]
    assert check_rate("t:two", limit=3) is True


def test_check_rate_stores_only_a_hash(db):
    check_rate("t:secret-name")
    stored = db.execute(text("SELECT key_hash FROM rate_counters")).scalars().all()
    assert stored
    assert all("secret-name" not in value and len(value) == 64 for value in stored)


def test_old_windows_are_deleted(engine, monkeypatch):
    # The cleanup counts from the window start, not from the current time.
    window_start, _ = ratelimit._window(60)
    with engine.begin() as connection:
        for name, age in (("old", timedelta(seconds=150)), ("recent", timedelta(seconds=70))):
            connection.execute(
                text(
                    "INSERT INTO rate_counters (key_hash, window_start, count) VALUES (:k, :w, 1)"
                ),
                {"k": name, "w": window_start - age},
            )
    monkeypatch.setattr(ratelimit, "_last_cleanup", float("-inf"))
    check_rate("t:clean")
    with engine.connect() as connection:
        kept = set(connection.execute(text("SELECT key_hash FROM rate_counters")).scalars())
    assert "old" not in kept
    assert "recent" in kept


def test_check_rate_commits_at_once(engine):
    """The counter row lock must not stay while the request runs."""
    assert check_rate("t:lock", limit=5) is True
    with engine.connect() as other:  # a different connection sees the committed count
        other.execute(text("SET lock_timeout = '1s'"))
        assert other.execute(text("SELECT count FROM rate_counters")).scalar() == 1
    assert check_rate("t:lock", limit=5) is True
    with engine.connect() as other:
        # A row lock that stays would give a timeout error here.
        other.execute(text("SET lock_timeout = '1s'"))
        other.execute(text("UPDATE rate_counters SET count = count"))
        other.rollback()


@pytest.fixture
def private_proxies(monkeypatch):
    monkeypatch.setattr(
        get_settings(), "trusted_proxies", ["172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16"]
    )


@pytest.fixture
def web_proxy(monkeypatch):
    """Use the setting of docker-compose.yml. The name web has the address 172.19.0.5."""
    addresses = {"web": "172.19.0.5"}

    def getaddrinfo(host, port, *args, **kwargs):
        if host not in addresses:
            raise socket.gaierror(-2, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addresses[host], 0))]

    monkeypatch.setattr(ratelimit.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(get_settings(), "trusted_proxies", ["web"])
    ratelimit._host_addresses.cache_clear()
    yield addresses
    ratelimit._host_addresses.cache_clear()


def test_only_the_web_container_is_a_trusted_proxy(web_proxy):
    first = client_key(request_with("172.19.0.5", "192.168.1.10"))
    second = client_key(request_with("172.19.0.5", "192.168.1.11"))
    # Two clients in a private network do not share one limit.
    assert first == client_key(request_with("192.168.1.10"))
    assert second == client_key(request_with("192.168.1.11"))
    assert first != second
    # A different container in the same network cannot set its address.
    other = client_key(request_with("172.19.0.6"))
    assert client_key(request_with("172.19.0.6", "192.168.1.10")) == other


def test_the_address_of_the_web_container_can_change(web_proxy, monkeypatch):
    client = client_key(request_with("192.168.1.10"))
    assert client_key(request_with("172.19.0.5", "192.168.1.10")) == client
    web_proxy["web"] = "172.19.0.9"
    later = time.monotonic() + ratelimit.HOST_SECONDS
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: later)
    assert client_key(request_with("172.19.0.9", "192.168.1.10")) == client
    assert client_key(request_with("172.19.0.5", "192.168.1.10")) != client


def test_an_unknown_proxy_name_gives_a_warning(web_proxy, caplog):
    web_proxy.clear()
    plain = client_key(request_with("172.19.0.5"))
    assert client_key(request_with("172.19.0.5", "192.168.1.10")) == plain
    assert "JG_TRUSTED_PROXIES" in caplog.text and "web" in caplog.text
    assert "192.168.1.10" not in caplog.text


def test_client_key_uses_rightmost_untrusted_forwarded_value(private_proxies):
    direct = client_key(request_with("172.18.0.2", "9.9.9.9"))
    # The client can add values on the left. Only the right values are real.
    assert client_key(request_with("172.18.0.2", "1.2.3.4, 9.9.9.9")) == direct
    assert client_key(request_with("10.0.0.9", "  9.9.9.9  ")) == direct
    assert client_key(request_with("172.18.0.2", "1.2.3.4, 10.0.0.5")) == client_key(
        request_with("172.18.0.2", "1.2.3.4")
    )
    assert client_key(request_with("172.18.0.2", "1.2.3.4, 5.6.7.8, 10.0.0.5")) == client_key(
        request_with("172.18.0.2", "5.6.7.8")
    )
    assert client_key(request_with("172.18.0.2", "1.2.3.4")) != direct


def test_client_key_all_trusted_forwarded_uses_client_host(private_proxies):
    plain = client_key(request_with("172.18.0.2"))
    assert client_key(request_with("172.18.0.2", "10.0.0.5, 192.168.1.1")) == plain


def test_client_key_ipv4_mapped_peer_is_trusted(private_proxies):
    mapped = client_key(request_with("::ffff:10.0.0.5", "9.9.9.9"))
    assert mapped == client_key(request_with("10.0.0.5", "9.9.9.9"))
    assert mapped != client_key(request_with("::ffff:10.0.0.5"))
    outside = client_key(request_with("::ffff:203.0.113.7", "9.9.9.9"))
    assert outside == client_key(request_with("203.0.113.7"))


def test_text_over_10000_chars_is_invalid_text(client, db):
    response = post(client, {"text": "x" * 10001})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_text"


def test_client_key_ignores_forwarded_for_from_other_hosts():
    plain = client_key(request_with("203.0.113.7"))
    assert client_key(request_with("203.0.113.7", "1.2.3.4")) == plain
    assert plain != client_key(request_with("203.0.113.8"))


def test_client_key_uses_the_full_ipv6_address():
    """Only the password delay uses the /64 network."""
    first = client_key(request_with("2001:db8:0:1::1"))
    assert first != client_key(request_with("2001:db8:0:1::2"))


def test_client_key_invalid_forwarded_for_uses_client_host(private_proxies):
    plain = client_key(request_with("172.18.0.2"))
    assert client_key(request_with("172.18.0.2", "not-an-ip")) == plain
    assert client_key(request_with("172.18.0.2", "9.9.9.9, not-an-ip")) == plain
    assert client_key(request_with("172.18.0.2", "")) == plain


def test_client_key_is_hex_and_hides_ip():
    key = client_key(request_with("203.0.113.7"))
    assert len(key) == 64
    int(key, 16)
    assert "203" not in key


def test_trusted_proxies_setting_is_comma_separated(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("JG_TRUSTED_PROXIES", "10.1.0.0/16, 127.0.0.1/32")
    settings = Settings()
    assert settings.trusted_proxies == ["10.1.0.0/16", "127.0.0.1/32"]


def test_trusted_proxies_can_be_a_host_name(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("JG_TRUSTED_PROXIES", "web, ::1")
    assert Settings().trusted_proxies == ["web", "::1"]


def test_trusted_proxies_has_a_safe_default(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("JG_TRUSTED_PROXIES", raising=False)
    assert Settings().trusted_proxies == ["127.0.0.1/32"]


@pytest.mark.parametrize("value", ["", " , ", "10.0.0/8", "10.0.0.300", "web/24", "a b"])
def test_an_incorrect_trusted_proxies_value_gives_a_clear_error(monkeypatch, value):
    from app.config import Settings

    monkeypatch.setenv("JG_TRUSTED_PROXIES", value)
    with pytest.raises(ValidationError, match="JG_TRUSTED_PROXIES"):
        Settings()


def test_no_word_fake_in_responses(client, db, published):
    post(client, {"text": BG_2_47, "ui_language": "en"})
    post(client, {"text": "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन"})
    post(client, {"text": "zzzz qqqq wwww xxxx vvvv"})
    post(client, {"text": ""})
    post(client, {"text": "abc"}, {"X-API-Key": "bad"})
    BODIES.append(client.get("/api/v1/passages/public/BG/2/47").text)
    BODIES.append(client.get("/api/v1/passages/public/BG/9/9").text)
    assert BODIES
    assert "fake" not in json.dumps(BODIES).lower()


def test_the_proxy_networks_are_parsed_one_time(private_proxies, monkeypatch):
    request = request_with("10.0.0.1", "203.0.113.7")
    client_key(request)
    calls = []
    real = ratelimit.ipaddress.ip_network
    monkeypatch.setattr(
        ratelimit.ipaddress, "ip_network", lambda *a, **k: calls.append(a) or real(*a, **k)
    )
    assert client_key(request) == client_key(request_with("203.0.113.7"))
    assert calls == []
