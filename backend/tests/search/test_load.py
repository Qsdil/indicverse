"""The load of the embedding model (m140). A short time limit must not stop it."""

import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import cli, worker
from app.config import get_settings
from app.main import create_app
from app.modules.search import embed
from app.modules.search.embed import DIMENSIONS, EmbedError, get_embedder, get_worker_embedder
from app.modules.search.loader import ModelLoader
from tests.quote.test_routes import URL


class SlowModel:
    """A server that needs some seconds for the first answer. An aborted request starts again.

    The event `release` ends the load immediately.
    """

    def __init__(self, seconds):
        self.seconds = seconds
        self.loaded = threading.Event()
        self.release = threading.Event()
        self.requests = 0
        model = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                texts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
                model.requests += 1
                if not model.loaded.is_set():
                    end = time.monotonic() + model.seconds
                    self.connection.setblocking(False)
                    while time.monotonic() < end and not model.release.is_set():
                        time.sleep(0.02)
                        try:
                            if self.connection.recv(1) == b"":
                                return  # The client closed the connection, so the load stops.
                        except BlockingIOError:
                            pass
                    self.connection.setblocking(True)
                    model.loaded.set()
                body = json.dumps({"embeddings": [[1.0] * DIMENSIONS for _ in texts]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def slow_model(monkeypatch):
    model = SlowModel(seconds=1)
    monkeypatch.setattr(get_settings(), "ollama_url", model.url)
    monkeypatch.setattr(get_settings(), "public_embed_seconds", 0.2)
    yield model
    model.server.shutdown()
    model.server.server_close()


def test_the_time_limits(monkeypatch):
    assert get_embedder().timeout == 3
    monkeypatch.setattr(get_settings(), "public_embed_seconds", 1.5)
    assert get_embedder().timeout == 1.5
    assert get_worker_embedder().timeout == 60


def test_the_start_of_the_api_loads_the_model_and_does_not_wait(slow_model):
    """The model is not ready until the test releases it, also on a slow machine."""
    slow_model.seconds = math.inf
    # If the start waits for the model, this timer ends the wait. Then the first check fails.
    timer = threading.Timer(60, slow_model.release.set)
    timer.daemon = True
    timer.start()
    with TestClient(create_app()) as client:
        timer.cancel()
        assert client.get("/api/health").status_code == 200
        assert not slow_model.release.is_set(), "The start of the API waits for the model."
        assert not slow_model.loaded.is_set()
        answer = client.post(URL, json={"text": "zzzz qqqq"}).json()
        assert (answer["verdict"], answer["semantic_skipped"]) == ("not_found", True)
        slow_model.release.set()
        assert slow_model.loaded.wait(10)
        answer = client.post(URL, json={"text": "zzzz qqqq"}).json()
        assert answer["semantic_skipped"] is False


def test_a_public_request_that_fails_starts_a_new_load(slow_model):
    """After a start of Ollama alone, each public request stops its own load."""
    slow_model.loaded.set()
    with TestClient(create_app()) as client:
        while not slow_model.requests:
            time.sleep(0.02)
        time.sleep(0.2)
        slow_model.loaded.clear()
        assert client.post(URL, json={"text": "zzzz qqqq"}).json()["semantic_skipped"] is True
        assert slow_model.loaded.wait(10)


def test_the_worker_waits_for_the_load(slow_model, monkeypatch, db):
    monkeypatch.setattr(embed, "WORKER_SECONDS", 0.2)
    worker.HANDLERS["embed_items"](db, {"items": []})
    assert slow_model.loaded.is_set()


@pytest.mark.parametrize("command", ["measure-semantic", "run-quote-set"])
def test_the_measurements_wait_for_the_load(slow_model, monkeypatch, tmp_path, capsys, command):
    """At a cold start, the time limit of the worker is too short for the load."""
    monkeypatch.setattr(embed, "WORKER_SECONDS", 0.2)
    path = tmp_path / "set.json"
    case = {"id": "a", "input": "zzzz qqqq wwww", "expected": "not_found", "expected_ref": None}
    path.write_text(json.dumps({"cases": [{**case, "kind": "other_text"}]}), encoding="utf-8")
    cli.main([command, str(path)])
    assert slow_model.loaded.is_set()
    assert "The embedder is not available" not in capsys.readouterr().err


def test_the_loader_tries_again_after_an_error(monkeypatch, caplog):
    monkeypatch.setattr("app.modules.search.loader.RETRY_SECONDS", 0.01)
    calls = []
    done = threading.Event()

    def load():
        calls.append(1)
        if len(calls) < 3:
            raise EmbedError("no answer")
        done.set()

    loader = ModelLoader(load)
    loader.start()
    assert done.wait(10)
    loader.stop()
    assert len(calls) == 3
    assert "no answer" in caplog.text
