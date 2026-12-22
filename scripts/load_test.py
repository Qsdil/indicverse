"""Measure the speed of the quote check with 50,000 synthetic verses.

Run the commands from the directory backend. The database is always jg_load, on the test server.
  uv run python ../scripts/load_test.py prepare      Make the database and the verses.
  uv run python ../scripts/load_test.py run          Send requests for 45 seconds from 10 clients.
  uv run python ../scripts/load_test.py explain      Show EXPLAIN ANALYZE of the search queries.
  uv run python ../scripts/load_test.py verdicts     Write the verdicts of many quotes as JSON.
  uv run python ../scripts/load_test.py compare      Compare the fast search with a full search.
  uv run python ../scripts/load_test.py drop         Delete the database jg_load.

The meaning search uses vectors that have no meaning, and a stub in place of Ollama. So the
times do not have the time of the model. JG_LOAD_SERVER changes the address of the server.
"""

import argparse
import hashlib
import json
import logging
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
SEED = BACKEND / "seed"
DATABASE = "jg_load"
SERVER = os.environ.get("JG_LOAD_SERVER", "postgresql+psycopg://jg:jg@localhost:5433")
KEY_PATH = Path(tempfile.gettempdir()) / "jg_load_key.pem"
API_PORT, STUB_PORT = 8765, 8766

# Set the values before the import of the application. This script never uses a different database.
os.environ["JG_DATABASE_URL"] = f"{SERVER}/{DATABASE}"
os.environ["JG_SECRET_KEY"] = "load-test-secret-key-not-for-production"
os.environ["JG_SIGNING_KEY_PATH"] = str(KEY_PATH)
os.environ["JG_OLLAMA_URL"] = f"http://127.0.0.1:{STUB_PORT}"
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402
import psycopg  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402
from rapidfuzz import fuzz, process  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db import get_engine  # noqa: E402
from app.modules.audit.service import canonical_json  # noqa: E402
from app.modules.quote.service import check_quote  # noqa: E402
from app.modules.releases import signing  # noqa: E402
from app.modules.search.embed import DIMENSIONS, EmbedError, FakeEmbedder  # noqa: E402
from app.modules.search.keyindex import KeyIndex, KeyRow  # noqa: E402
from app.modules.search.normalize import text_key, to_key  # noqa: E402
from app.modules.testing.quote_set import run_quote_set  # noqa: E402
from app.modules.texts.importer import make_text  # noqa: E402

VERSES = 50_000
# The quote set uses these names of the Gita.
ALIASES = {"BG": ["BG", "Gita", "Bhagavad Gita", "गीता", "भगवद्गीता"]}
VERSES_IN_SOURCE = 5_000
VERSES_IN_CHAPTER = 100
VERSES_IN_RELEASE = 500
# The disk space for one verse, with the indexes and the write-ahead log.
DISK_FOR_VERSE = 32_000
KEEP_DISK = 1_500_000_000


def connect(database: str = DATABASE) -> psycopg.Connection:
    url = SERVER.replace("+psycopg", "", 1)
    return psycopg.connect(f"{url}/{database}", autocommit=True)


def sample() -> dict:
    return json.loads((SEED / "gita_sample.json").read_text(encoding="utf-8"))


class Maker:
    """Make verses from parts of the words of the sample, and translations from its words."""

    def __init__(self, data: dict, seed: int) -> None:
        self.random = random.Random(seed)
        self.shapes = [
            [len(pada.split()) for pada in entry["padas"][-2:]] for entry in data["passages"]
        ]
        words = [
            word.strip("।॥")
            for entry in data["passages"]
            for pada in entry["padas"]
            for word in pada.split()
        ]
        consonants = range(0x0915, 0x093A)
        self.heads, self.tails = [], []
        for word in words:
            # Cut a word before a consonant that does not come after a virama.
            cuts = [
                i
                for i in range(2, len(word) - 1)
                if ord(word[i]) in consonants and word[i - 1] != "\u094d"
            ]
            if cuts:
                cut = cuts[len(cuts) // 2]
                self.heads.append(word[:cut])
                self.tails.append(word[cut:])
        self.english = [word for entry in data["translations"] for word in entry["text"].split()]

    def verse(self) -> list[str]:
        lines = []
        for count, mark in zip(self.random.choice(self.shapes), ("।", "॥"), strict=True):
            line = [
                self.random.choice(self.heads) + self.random.choice(self.tails)
                for _ in range(max(2, count - 1))
            ]
            lines.append(" ".join([*line, mark]))
        return lines

    def translation(self) -> str:
        return " ".join(self.random.choices(self.english, k=self.random.randint(15, 35)))


def vector_bytes(name: str) -> bytes:
    """Give a stable vector of length 1 in the binary form of pgvector."""
    raw = struct.unpack(f">{DIMENSIONS}i", hashlib.shake_256(name.encode()).digest(4 * DIMENSIONS))
    length = sum(v * v for v in raw) ** 0.5
    return struct.pack(f">HH{DIMENSIONS}f", DIMENSIONS, 0, *(v / length for v in raw))


def fake_vector(text: str) -> bytes:
    return struct.pack(f">HH{DIMENSIONS}f", DIMENSIONS, 0, *FakeEmbedder().embed([text])[0])


def sha256(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def check_disk(minimum: int) -> None:
    free = shutil.disk_usage("/").free
    print(f"Free disk: {free / 1e9:.1f} GB")
    if free < minimum:
        sys.exit(f"The script needs {minimum / 1e9:.1f} GB of free disk.")


def prepare(count: int) -> None:
    check_disk(KEEP_DISK + count * DISK_FOR_VERSE)
    start = time.monotonic()
    with connect("postgres") as server:
        server.execute(f"CREATE DATABASE {DATABASE}")
    KEY_PATH.unlink(missing_ok=True)
    signing.generate_key(str(KEY_PATH))
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    command.upgrade(config, "head")

    data = sample()
    english = {entry["ref"]: entry for entry in data["translations"]}
    verses = [("BG", e["ref"], e["chapter"], e["verse"], e["padas"]) for e in data["passages"]]
    maker = Maker(data, seed=1)
    for number in range(count - len(verses)):
        source, place = divmod(number, VERSES_IN_SOURCE)
        chapter, verse = divmod(place, VERSES_IN_CHAPTER)
        code = f"S{source}"
        ref = f"{code} {chapter + 1}.{verse + 1}"
        verses.append((code, ref, chapter + 1, verse + 1, maker.verse()))

    with connect() as db:
        # Make the indexes of the vectors at the end. This is much faster.
        db.execute("SET maintenance_work_mem = '250MB'")
        # The shared memory of the container is too small for a parallel build.
        db.execute("SET max_parallel_maintenance_workers = 0")
        indexes = db.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname LIKE '%embedding_idx'"
        ).fetchall()
        for name, _ in indexes:
            db.execute(f"DROP INDEX {name}")
        user = uuid.uuid4()
        db.execute(
            "INSERT INTO users (id, email, display_name, password_hash) "
            "VALUES (%s, 'load@example.org', 'Load test', 'none')",
            (user,),
        )
        editions = {}
        for code in dict.fromkeys(verse[0] for verse in verses):
            row = db.execute(
                "INSERT INTO sources (code, title_en, aliases, period, area) "
                "VALUES (%s, %s, %s, 'ancient', 'gita_yoga') RETURNING id",
                (code, f"Source {code}", ALIASES.get(code, [code])),
            ).fetchone()
            edition = uuid.uuid4()
            db.execute(
                "INSERT INTO editions (id, source_id, code, title) VALUES (%s, %s, %s, %s)",
                (edition, row[0], f"{code}-ED", f"Edition {code}"),
            )
            editions[code] = edition
        for first in range(0, len(verses), VERSES_IN_RELEASE):
            rows = verses[first : first + VERSES_IN_RELEASE]
            write_release(db, rows, editions, english, maker, user)
        for _, definition in indexes:
            db.execute(definition)
        db.execute("VACUUM ANALYZE")
        size = db.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()
    print(f"Made {len(verses)} verses in {time.monotonic() - start:.0f} s. Size: {size[0]}")
    check_disk(0)


def write_release(db, rows, editions, english, maker, user) -> None:
    release = uuid.uuid4()
    passages, translations, items = [], [], []
    for code, ref, chapter, verse, padas in rows:
        text_dev, iast = make_text(padas)
        item = uuid.uuid4()
        passages.append(
            (uuid.uuid4(), item, editions[code], ref, chapter, verse, Jsonb(padas), text_dev, iast)
            + (to_key(text_dev), "released", 1, user, release, fake_vector(text_dev))
        )
        content = {"ref": ref, "padas": padas, "text_dev": text_dev}
        items.append(("passage", item, sha256(content)))
        entry = english.get(ref) or {"translator": "Nobody", "text": maker.translation()}
        item_t, text = uuid.uuid4(), entry["text"]
        translations.append(
            (uuid.uuid4(), item_t, item, "en", entry["translator"], text, text_key(text))
            + ("released", 1, user, release, vector_bytes(text))
        )
        content = {"ref": ref, "language": "en", "translator": entry["translator"], "text": text}
        items.append(("translation", item_t, sha256(content)))
    at = datetime.now(UTC)
    manifest = {
        "items": [
            {"type": kind, "item_id": str(item), "version": 1, "content_sha256": digest}
            for kind, item, digest in items
        ],
        "at": at.isoformat(),
        "releaser_id": str(user),
        "note": None,
    }
    reviews = [(uuid.uuid4(), kind, item) for kind, item, _ in items]
    tables = {
        "review_items (id, item_type, item_id, version, area, status, author_id)": [
            (one, kind, item, 1, "gita_yoga", "approved", user) for one, kind, item in reviews
        ],
        "approvals (id, review_item_id, approver_id, role, decision)": [
            (uuid.uuid4(), one, user, "reviewer", "approve") for one, _, _ in reviews
        ],
        "passages (id, item_id, edition_id, ref, chapter, verse, padas, text_dev, iast, "
        "key_slp1, status, version, created_by, release_id, embedding)": passages,
        "translations (id, item_id, passage_item_id, language, translator, text, key_norm, "
        "status, version, created_by, release_id, embedding)": translations,
    }
    with db.transaction():
        db.execute(
            "INSERT INTO releases (id, manifest, manifest_sha256, signature, releaser_id, at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (release, Jsonb(manifest), signing.manifest_sha256(manifest))
            + (signing.sign(manifest), user, at),
        )
        for target, values in tables.items():
            with db.cursor().copy(f"COPY {target} FROM STDIN (FORMAT binary)") as copy:
                copy.set_types(types_of(target))
                for value in values:
                    copy.write_row(value)


def types_of(target: str) -> list[str]:
    special = {
        "chapter": "int4", "verse": "int4", "version": "int4", "padas": "jsonb",
        # The bytes of the vector are already in its binary form.
        "embedding": "bytea",
    }  # fmt: skip
    varchar = {"item_type", "area", "status", "role", "decision", "language"}
    names = target.split("(")[1].rstrip(")").split(", ")
    return [
        special.get(n)
        or ("uuid" if n == "id" or n.endswith(("_id", "_by")) else None)
        or ("varchar" if n in varchar else "text")
        for n in names
    ]


def change_letters(text: str, count: int, rng: random.Random) -> str:
    """Replace some consonants of a Devanagari text with different consonants."""
    places = [i for i, char in enumerate(text) if 0x0915 <= ord(char) <= 0x0939]
    chars = list(text)
    for place in rng.sample(places, min(count, len(places))):
        chars[place] = rng.choice([c for c in "कगतदनपमरलवसह" if c != chars[place]])
    return "".join(chars)


def make_inputs(count: int, seed: int) -> list[tuple[str, str]]:
    """Make user texts of some kinds. Each text of the same seed is the same."""
    rng = random.Random(seed)
    other = Maker(sample(), seed=seed + 1000)
    with connect() as db:
        ids = [row[0] for row in db.execute("SELECT ref FROM passages ORDER BY ref")]
        out = []

        def stored() -> tuple[list[str], str]:
            return db.execute(
                "SELECT p.padas, t.text FROM passages p "
                "JOIN translations t ON t.passage_item_id = p.item_id WHERE p.ref = %s",
                (rng.choice(ids),),
            ).fetchone()

        makers = {
            "verse": lambda: " ".join(stored()[0]),
            "line": lambda: stored()[0][-1],
            "verse with 3 wrong letters": lambda: change_letters(" ".join(stored()[0]), 3, rng),
            "line with 2 wrong letters": lambda: change_letters(stored()[0][-1], 2, rng),
            "two words with 1 wrong letter": lambda: change_letters(
                " ".join(stored()[0][-1].split()[:2]), 1, rng
            ),
            "translation": lambda: stored()[1],
            "part of a translation": lambda: " ".join(stored()[1].split()[:9]),
            "unknown Sanskrit": lambda: " ".join(other.verse()),
            "unknown English": other.translation,
            "two verses": lambda: "\n\n".join(" ".join(stored()[0]) for _ in range(2)),
            "1000 characters": lambda: "\n".join(
                change_letters(line, 2, rng) for _ in range(12) for line in stored()[0]
            )[:1000],
        }
        kinds = list(makers)
        for number in range(count):
            kind = kinds[number % len(kinds)]
            out.append((kind, makers[kind]()))
    return out


def make_lines(count: int, seed: int) -> list[tuple[str, str]]:
    """Make texts with no line break and no danda, so the program gets one long piece."""
    rng = random.Random(seed)
    with connect() as db:
        rows = db.execute(
            "SELECT p.padas, p.iast, t.text FROM passages p "
            "JOIN translations t ON t.passage_item_id = p.item_id ORDER BY p.ref"
        ).fetchall()

    def line(text: str) -> str:
        return " ".join(re.sub(r"[।॥|]", " ", text).split())

    def verses(column: int) -> list[str]:
        return [line(" ".join(row[0]) if column == 0 else row[1]) for row in rng.sample(rows, 12)]

    def with_translation() -> str:
        row = rng.choice(rows)
        return f"{line(row[1])} {row[2]} {rng.choice(rows)[2]}"

    def without_marks() -> str:
        text = unicodedata.normalize("NFD", line(rng.choice(rows)[1]))
        return "".join(char for char in text if not unicodedata.combining(char))

    makers = {
        "verses on one line": lambda: " ".join(verses(0))[:1000],
        "IAST verses on one line": lambda: " ".join(verses(1))[:1000],
        "verse and translations on one line": with_translation,
        "verses with wrong letters on one line": lambda: " ".join(
            change_letters(verse, 2, rng) for verse in verses(0)
        )[:1000],
        "IAST verse without marks": without_marks,
    }
    kinds = list(makers)
    return [(kind, makers[kind]()) for kind in (kinds[n % len(kinds)] for n in range(count))]


class Stub(BaseHTTPRequestHandler):
    """Answer as Ollama, immediately."""

    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        texts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
        body = json.dumps({"embeddings": FakeEmbedder().embed(texts)}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def percentile(values: list[float], part: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * part))]


def report(name: str, values: list[float]) -> None:
    half, high = percentile(values, 0.5), percentile(values, 0.95)
    print(f"{name:32} {len(values):5} {half:8.3f} {high:8.3f} {max(values):8.3f}")


def warm_up() -> None:
    """Read the tables and the indexes into memory. The disk of a test machine can be slow."""
    with connect() as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS pg_prewarm")
        db.execute(
            "SELECT pg_prewarm(oid, 'read') FROM pg_class "
            "WHERE relname ~ '^(passages|translations)' AND relkind IN ('r', 'i')"
        )


def sign_again() -> None:
    """Make a new key and sign the releases with it. A restart of the machine deletes the key."""
    signing.generate_key(str(KEY_PATH))
    with connect() as db, db.transaction():
        for release, manifest in db.execute("SELECT id, manifest FROM releases").fetchall():
            db.execute(
                "UPDATE releases SET signature = %s, valid = true WHERE id = %s",
                (signing.sign(manifest), release),
            )


def run(clients: int, seconds: int) -> None:
    if not KEY_PATH.exists():
        sign_again()
    warm_up()
    print(subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
    stub = ThreadingHTTPServer(("127.0.0.1", STUB_PORT), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    server = [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory"]
    start = time.monotonic()
    api = subprocess.Popen(
        [*server, "--port", str(API_PORT), "--log-level", "warning"], cwd=BACKEND
    )
    url = f"http://127.0.0.1:{API_PORT}"
    times: dict[str, list[float]] = defaultdict(list)
    statuses: dict[int, int] = defaultdict(int)
    try:
        while True:
            try:
                httpx.get(f"{url}/api/health", timeout=5).raise_for_status()
                break
            except httpx.HTTPError:
                if api.poll() is not None:
                    sys.exit("The api stopped.")
                time.sleep(0.2)
        print(f"Start of the api: {time.monotonic() - start:.1f} s")
        inputs = make_inputs(1100, seed=7)
        random.Random(3).shuffle(inputs)
        position = iter(range(10**9))
        end = time.monotonic() + seconds

        def work() -> None:
            with httpx.Client(timeout=120) as client:
                while time.monotonic() < end:
                    number = next(position)
                    kind, text = inputs[number % len(inputs)]
                    # Each request has a different client address, so no request gets a 429.
                    address = f"10.{number >> 16 & 255}.{number >> 8 & 255}.{number & 255}"
                    begin = time.monotonic()
                    response = client.post(
                        f"{url}/api/v1/quote/check",
                        json={"text": text},
                        headers={"X-Forwarded-For": address},
                    )
                    times[kind].append(time.monotonic() - begin)
                    statuses[response.status_code] += 1

        threads = [threading.Thread(target=work) for _ in range(clients)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        api.terminate()
        api.wait()
        stub.shutdown()
    print(f"{clients} clients, {seconds} s, statuses {dict(statuses)}")
    print(f"{'kind':32} {'count':>5} {'p50 s':>8} {'p95 s':>8} {'max s':>8}")
    for kind in sorted(times):
        report(kind, times[kind])
    report("all", [value for values in times.values() for value in values])
    print(subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())


def verdicts(path: str, count: int) -> None:
    """Write the answers, to compare them before and after a change."""
    quotes = json.loads((SEED / "quote_set_sample.json").read_text(encoding="utf-8"))["cases"]
    out = []
    with Session(get_engine()) as session:
        quote_set = run_quote_set(session, quotes, FakeEmbedder())
        print(f"Quote set: false_found {quote_set.false_found}, ", end="")
        print(f"located {quote_set.located} of {quote_set.real_quotes}")
        for kind, text in make_inputs(count, seed=11):
            begin = time.monotonic()
            result = check_quote(session, text, FakeEmbedder())
            out.append(
                {
                    "kind": kind,
                    "text": text,
                    "verdict": result.verdict,
                    "parts": [part.verdict for part in result.parts],
                    "results": [
                        [m.passage.ref, m.match_kind, round(m.score, 6)] for m in result.all_results
                    ],
                    "seconds": round(time.monotonic() - begin, 3),
                }
            )
            session.rollback()
    Path(path).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Wrote {len(out)} answers to {path}.")


class NoEmbedder:
    """Stop the meaning search. It is the same in the two searches of compare()."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise EmbedError("This comparison has no meaning search.")


def compare(seconds: int, seed: int) -> None:
    """Compare the fast search with a search that reads each key, for some kinds of texts."""
    fast = KeyIndex.near, KeyIndex.with_line

    def most_similar(index: KeyIndex, letters: str) -> list[KeyRow]:
        rows = index.public_rows
        keys = [row.key for row in rows]
        scorer = fuzz.partial_ratio
        found = process.extract(letters, keys, scorer=scorer, score_cutoff=40, limit=200)
        return [rows[number] for _, _, number in found]

    full = lambda index, key, lowest: index.public_rows, most_similar  # noqa: E731
    inputs = [*make_inputs(400, seed), *make_lines(400, seed)]
    random.Random(seed).shuffle(inputs)
    kinds: dict[str, int] = defaultdict(int)
    verdicts_differ = results_differ = 0
    logging.disable(logging.WARNING)
    end = time.monotonic() + seconds
    with Session(get_engine()) as session:
        for kind, text in inputs:
            if time.monotonic() > end:
                break
            answers = []
            for KeyIndex.near, KeyIndex.with_line in (fast, full):
                result = check_quote(session, text, NoEmbedder())
                session.rollback()
                parts = [(part.text, part.verdict) for part in result.parts]
                refs = [
                    (m.passage.ref, m.match_kind, round(m.score, 6)) for m in result.all_results
                ]
                answers.append(((result.verdict, parts), refs))
            kinds[kind] += 1
            if answers[0] != answers[1]:
                results_differ += 1
                verdicts_differ += answers[0][0] != answers[1][0]
                print(f"{kind} | {text}\n  fast {answers[0]}\n  full {answers[1]}")
    KeyIndex.near, KeyIndex.with_line = fast
    print(dict(kinds))
    print(f"inputs {sum(kinds.values())}, ", end="")
    print(f"different verdicts {verdicts_differ}, different answers {results_differ}")


def explain() -> None:
    """Show the plan of each slow query of one check with wrong letters."""
    texts = dict(make_inputs(11, seed=5))
    busy = False

    def show(connection, cursor, statement, parameters, context, executemany) -> None:
        nonlocal busy
        if busy or not statement.startswith(("SELECT", "WITH")):
            return
        busy = True
        begin = time.monotonic()
        with connection.connection.cursor() as own:
            own.execute(f"EXPLAIN (ANALYZE, BUFFERS) {statement}", parameters)
            plan = [row[0] for row in own.fetchall()]
        busy = False
        if time.monotonic() - begin > 0.02:
            print("\n" + " ".join(statement.split())[:150] + " ...")
            print("\n".join(line[:180] for line in plan))

    with Session(get_engine()) as session:
        # Do not show the queries that read all the keys at the start of a process.
        check_quote(session, texts["verse"], FakeEmbedder())
    event.listen(get_engine(), "before_cursor_execute", show)
    with Session(get_engine()) as session:
        for kind in ("verse with 3 wrong letters", "unknown English"):
            print(f"\n=== {kind}: {texts[kind]}")
            check_quote(session, texts[kind], FakeEmbedder())
            session.rollback()


def drop() -> None:
    with connect("postgres") as server:
        server.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
    KEY_PATH.unlink(missing_ok=True)
    print(f"Deleted the database {DATABASE}.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("prepare")
    make.add_argument("--verses", type=int, default=VERSES)
    for name in ("explain", "drop"):
        sub.add_parser(name)
    load = sub.add_parser("run")
    load.add_argument("--clients", type=int, default=10)
    load.add_argument("--seconds", type=int, default=45)
    answers = sub.add_parser("verdicts")
    answers.add_argument("file")
    answers.add_argument("--count", type=int, default=220)
    both = sub.add_parser("compare")
    both.add_argument("--seconds", type=int, default=50)
    both.add_argument("--seed", type=int, default=21)
    args = parser.parse_args()
    if args.command == "run":
        run(args.clients, args.seconds)
    elif args.command == "verdicts":
        verdicts(args.file, args.count)
    elif args.command == "compare":
        compare(args.seconds, args.seed)
    elif args.command == "prepare":
        prepare(args.verses)
    else:
        {"explain": explain, "drop": drop}[args.command]()


if __name__ == "__main__":
    main()
