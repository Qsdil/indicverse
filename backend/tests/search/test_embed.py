import json
import math
import ssl
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.modules.register.models import Edition, Source
from app.modules.search.embed import (
    DIMENSIONS,
    EmbedError,
    FakeEmbedder,
    OllamaEmbedder,
    embed_items,
    get_embedder,
)
from app.modules.texts.importer import import_texts
from app.modules.texts.models import Passage, Translation
from tests.conftest import make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"

LIST = ",".join(["1"] * 1024)


@pytest.fixture
def imported(db):
    source = Source(code="BG", title_en="Bhagavad Gita", aliases=["BG"], period="ancient")
    source.area = "gita_yoga"
    db.add(source)
    db.flush()
    db.add(Edition(source_id=source.id, code="BG-SAMPLE", title="Sample"))
    db.flush()
    author = make_user(db, "developer", totp=True)
    import_texts(db, json.loads(FIXTURE.read_text(encoding="utf-8")), author)


def test_fake_embedder_is_stable_and_unit_length():
    fake = FakeEmbedder()
    one, two = fake.embed(["धर्मक्षेत्रे", "धर्मक्षेत्रे"])
    other = fake.embed(["karma"])[0]
    assert one == two
    assert one != other
    assert len(one) == DIMENSIONS == 1024
    assert math.isclose(math.sqrt(sum(v * v for v in one)), 1.0, rel_tol=1e-9)


def test_ollama_embedder_request_shape():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), json.loads(request.content)))
        return httpx.Response(200, json={"embeddings": [[0.5] * 1024, [0.25] * 1024]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = OllamaEmbedder("http://ollama:11434", "bge-m3", client=client).embed(["a", "b"])
    assert seen == [
        (
            "POST",
            "http://ollama:11434/api/embed",
            {"model": "bge-m3", "input": ["a", "b"]},
        )
    ]
    assert result == [[0.5] * 1024, [0.25] * 1024]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="error"),
        httpx.Response(200, json={"embeddings": [[0.5] * 1024]}),
        httpx.Response(200, json={"embeddings": [[0.5] * 10, [0.5] * 10]}),
        httpx.Response(200, json={"other": 1}),
        httpx.Response(200, json={"embeddings": [[0.5] * 1024, ["0.5"] * 1024]}),
        httpx.Response(200, json={"embeddings": [[0.5] * 1024, [None] * 1024]}),
        httpx.Response(200, json={"embeddings": [[0.5] * 1024, [True] * 1024]}),
        httpx.Response(200, text='{"embeddings": [[%s], [%s]]}' % (LIST, LIST.replace("1", "NaN"))),
        # The cosine distance to a zero vector is not a number.
        httpx.Response(200, json={"embeddings": [[0.5] * 1024, [0] * 1024]}),
    ],
)
def test_ollama_embedder_raises_embed_error(response):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: response))
    with pytest.raises(EmbedError):
        OllamaEmbedder("http://ollama:11434", "bge-m3", client=client).embed(["a", "b"])


def test_ollama_embedder_wraps_network_error():
    def handler(request):
        raise httpx.ConnectError("down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(EmbedError):
        OllamaEmbedder("http://ollama:11434", "bge-m3", client=client).embed(["a"])


@pytest.mark.parametrize("url", ["http://ollama:port", "http://[", "ollama:11434"])
def test_ollama_embedder_wraps_an_invalid_url(url):
    with pytest.raises(EmbedError):
        OllamaEmbedder(url, "bge-m3").embed(["a"])


def test_get_embedder_uses_settings():
    embedder = get_embedder()
    assert isinstance(embedder, OllamaEmbedder)
    assert embedder.model == "bge-m3"


def test_embed_items_writes_vectors(db, imported):
    passage = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    translation = db.execute(
        select(Translation).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()
    missing = "00000000-0000-0000-0000-000000000000"
    payload = {
        "items": [
            ["passage", str(passage.item_id), passage.version],
            ["translation", str(translation.item_id), translation.version],
            ["passage", missing, 1],
        ]
    }
    embed_items(db, payload, FakeEmbedder())
    db.refresh(passage)
    db.refresh(translation)
    fake = FakeEmbedder()
    assert list(passage.embedding) == pytest.approx(fake.embed([passage.text_dev])[0], abs=1e-6)
    assert list(translation.embedding) == pytest.approx(fake.embed([translation.text])[0], abs=1e-6)


def test_embed_items_uses_batches_of_16(db, imported):
    rows = db.execute(select(Passage)).scalars().all()
    sizes = []

    class Counting(FakeEmbedder):
        def embed(self, texts):
            sizes.append(len(texts))
            return super().embed(texts)

    items = [["passage", str(row.item_id), row.version] for row in rows] * 20
    embed_items(db, {"items": items}, Counting())
    assert sizes and max(sizes) <= 16
    assert sum(sizes) == len({tuple(i) for i in items})


def test_the_calls_read_the_certificates_only_one_time(monkeypatch):
    """This needs 19 ms of processor time, and almost no address of the service uses TLS."""
    made = []
    make = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda **kw: made.append(kw) or make(**kw))
    for _ in range(3):
        with pytest.raises(EmbedError):
            OllamaEmbedder("http://127.0.0.1:9", "m").embed(["one"])
    assert len(made) <= 1
