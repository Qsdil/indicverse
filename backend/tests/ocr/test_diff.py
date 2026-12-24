import time
import uuid

import pytest

from app.modules.jobs.models import Job
from app.modules.ocr.diff import clusters, diff_runs
from app.modules.ocr.models import OcrRun
from tests.conftest import login_as, make_user
from tests.ocr import fake_engines, test_ocr_job

# Use the fixtures of the OCR job tests.
add_page = test_ocr_job.add_page
file = test_ocr_job.file
storage = test_ocr_job.storage
use_engines = test_ocr_job.use_engines
_run = test_ocr_job._run


def _make(*texts, boxes=None):
    lines = [
        {"text": text, "confidence": 0.9, "box": (boxes or {}).get(text, [1, 2, 3, 4])}
        for text in texts
    ]
    return OcrRun(text="\n".join(texts), confidence=0.9, lines=lines)


def _agreement(a, b):
    from app.modules.ocr.diff import agreement

    return agreement(diff_runs(a, b))


def test_equal_runs_have_no_difference():
    rows = diff_runs(_make("कर्म योग", "धर्म"), _make("कर्म योग", "धर्म"))
    assert len(rows) == 2
    assert all(row.line_a == row.line_b for row in rows)
    assert all(all(span.same for span in row.spans_a + row.spans_b) for row in rows)
    assert _agreement(_make("कर्म योग", "धर्म"), _make("कर्म योग", "धर्म")) == 1.0


def test_changed_vowel_sign_marks_full_cluster():
    (row,) = diff_runs(_make("कि"), _make("की"))
    assert [(s.text, s.same) for s in row.spans_a] == [("कि", False)]
    assert [(s.text, s.same) for s in row.spans_b] == [("की", False)]
    (row,) = diff_runs(_make("राम कि"), _make("राम की"))
    assert [(s.text, s.same) for s in row.spans_a] == [("राम ", True), ("कि", False)]
    assert [(s.text, s.same) for s in row.spans_b] == [("राम ", True), ("की", False)]


def test_missing_line_in_b():
    a = _make("एक", "दो", "तीन", boxes={"दो": [9, 9, 9, 9]})
    rows = diff_runs(a, _make("एक", "तीन"))
    assert [(r.line_a, r.line_b) for r in rows] == [("एक", "एक"), ("दो", None), ("तीन", "तीन")]
    assert rows[1].box == [9, 9, 9, 9]
    assert rows[1].spans_b == []
    assert [(s.text, s.same) for s in rows[1].spans_a] == [("दो", False)]


def test_missing_line_in_a_uses_the_box_of_b():
    rows = diff_runs(_make("एक"), _make("एक", "दो", boxes={"दो": [5, 6, 7, 8]}))
    assert rows[1].line_a is None
    assert rows[1].box == [5, 6, 7, 8]


def test_a_row_uses_the_box_of_a():
    rows = diff_runs(
        _make("एक", boxes={"एक": [1, 1, 1, 1]}), _make("एक", boxes={"एक": [2, 2, 2, 2]})
    )
    assert rows[0].box == [1, 1, 1, 1]


def test_two_empty_runs_agree():
    assert diff_runs(_make(), _make()) == []
    assert _agreement(_make(), _make()) == 1.0


def test_one_empty_run_has_no_agreement():
    assert _agreement(_make("एक"), _make()) == 0.0


def test_clusters_keep_conjuncts_and_signs_together():
    assert clusters("क्ष") == ["क्ष"]
    assert clusters("कि") == ["कि"]
    assert clusters("क़") == ["क़"]
    assert clusters("क्\u200dष") == ["क्\u200dष"]
    assert clusters("क्\u200cष") == ["क्\u200cष"]
    assert clusters("अ\u0951\u1cd2") == ["अ\u0951\u1cd2"]
    assert clusters("अ\u1cd3") == ["अ\u1cd3"]
    assert clusters("कर्म") == ["क", "र्म"]


def test_agreement_counts_clusters():
    # One of two clusters is equal in each line.
    assert _agreement(_make("कि"), _make("की")) == 0.0
    assert _agreement(_make("काम"), _make("कार")) == pytest.approx(0.5)


def test_a_page_of_100_lines_is_fast():
    lines = [f"श्लोक {n} धर्मक्षेत्रे कुरुक्षेत्रे समवेता युयुत्सवः" for n in range(100)]
    other = [line.replace("धर्म", "धर्‍म") if n % 3 == 0 else line for n, line in enumerate(lines)]
    start = time.process_time()
    rows = diff_runs(_make(*lines), _make(*other))
    assert time.process_time() - start < 2
    assert len(rows) == 100


def _page_with_runs(db, add_page):
    page = add_page()
    _run(db, page)
    return page


def test_the_diff_route_gives_rows_and_agreement(db, client, add_page):
    page = _page_with_runs(db, add_page)
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    body = client.get(f"/api/v1/pages/{page.id}/diff").json()
    assert body["page_id"] == str(page.id)
    assert len(body["rows"]) == 1
    row = body["rows"][0]
    assert (row["line_a"], row["line_b"], row["box"]) == ("कर्म a", "कर्म b", [1, 2, 3, 4])
    assert [s["same"] for s in row["spans_a"]] == [True, False]
    assert 0 < body["agreement"] < 1


def test_diff_needs_two_runs(db, client, add_page):
    page = add_page()
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    response = client.get(f"/api/v1/pages/{page.id}/diff")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ocr_not_ready"


def test_diff_needs_a_done_job(db, client, add_page):
    page = _page_with_runs(db, add_page)
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    job = db.query(Job).filter(Job.type == "ocr_page").one()
    job.status = "failed"
    db.flush()
    assert client.get(f"/api/v1/pages/{page.id}/diff").status_code == 409


def test_diff_route_roles_and_missing_page(db, client, add_page):
    page = _page_with_runs(db, add_page)
    url = f"/api/v1/pages/{page.id}/diff"
    assert client.get(url).status_code == 401
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    assert client.get(url).status_code == 200
    assert client.get(f"/api/v1/pages/{uuid.uuid4()}/diff").status_code == 404


def test_blank_page_diff_has_full_agreement(db, client, add_page, use_engines):
    use_engines("blank_a", "blank_b")
    page = _page_with_runs(db, add_page)
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    body = client.get(f"/api/v1/pages/{page.id}/diff").json()
    assert (body["rows"], body["agreement"]) == ([], 1.0)


def test_the_diff_uses_the_latest_run(db, client, add_page, monkeypatch):
    page = _page_with_runs(db, add_page)
    monkeypatch.setattr(fake_engines.a, "text", "same")
    monkeypatch.setattr(fake_engines.b, "text", "same")
    _run(db, page)
    login_as(client, make_user(db, "reviewer", area="gita_yoga", totp=True))
    assert client.get(f"/api/v1/pages/{page.id}/diff").json()["agreement"] == 1.0
