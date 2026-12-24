import argparse
import getpass
import json
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from neo4j.exceptions import DriverError, Neo4jError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.errors import AppError
from app.modules.auth.models import User
from app.modules.auth.service import create_user, normalize_email
from app.modules.auth.totp import encrypt_secret
from app.modules.graph.neo4j_sync import get_driver, rebuild
from app.modules.jobs.service import enqueue
from app.modules.knowledge.models import Node, NodeEmbedding
from app.modules.knowledge.service import public_nodes
from app.modules.llm.client import get_llm
from app.modules.ocr.benchmark import BenchmarkError, run_benchmark
from app.modules.questions.service import enqueue_rules, rules_to_write
from app.modules.releases.signing import generate_key
from app.modules.search.embed import Embedder, EmbedError, get_worker_embedder, load_model
from app.modules.testing.paths import PATHS
from app.modules.testing.quote_set import QuoteSetReport, run_quote_set
from app.modules.testing.runner import load_test_set, report, run_test_set
from app.modules.testing.samples import load_rules
from app.modules.testing.semantic import NoVectorsError, SemanticReport, measure_semantic
from app.modules.texts.importer import import_texts, writer_role
from app.modules.users.service import validate_roles
from app.modules.words import service as words_service

MIN_PASSWORD_LENGTH = 12

Measure = Callable[[Session, list[dict[str, Any]], Embedder], QuoteSetReport | SemanticReport]
MEASUREMENTS: dict[str, Measure] = {
    "run-quote-set": run_quote_set,
    "measure-semantic": measure_semantic,
}


def read_password() -> str | None:
    """Ask on a terminal. In each other case, read one line from standard input."""
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Password again: ") != password:
        print("The passwords do not match.", file=sys.stderr)
        return None
    return password


def create_user_command(
    email: str, name: str, role: str, area: str | None, totp_secret: str | None
) -> int:
    if totp_secret is not None and get_settings().env != "test":
        print("The option --totp-secret works only with JG_ENV=test.", file=sys.stderr)
        return 1
    try:
        validate_roles([(role, area)])
    except AppError as error:
        print(error.message, file=sys.stderr)
        return 1
    password = read_password()
    if password is None:
        return 1
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"The password needs {MIN_PASSWORD_LENGTH} or more characters.", file=sys.stderr)
        return 1
    with Session(get_engine()) as session:
        try:
            user = create_user(
                session, email=email, display_name=name, password=password, role=role, area=area
            )
        except AppError:
            print(f"A user with the email {normalize_email(email)} exists.", file=sys.stderr)
            return 1
        if totp_secret is not None:
            user.totp_secret_enc = encrypt_secret(totp_secret)
            user.totp_enabled = True
        session.commit()
        print(f"Created {role} {user.email}.")
    return 0


def import_texts_command(path: str, actor_email: str) -> int:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    with Session(get_engine()) as session:
        actor = session.execute(
            select(User).where(User.email == normalize_email(actor_email))
        ).scalar_one_or_none()
        if actor is None:
            print("The actor user does not exist.", file=sys.stderr)
            return 1
        role = writer_role(session, actor)
        if role is None:
            print("The actor needs the role developer or superadmin.", file=sys.stderr)
            return 1
        result = import_texts(session, data, actor, role)
        session.commit()
        print(
            f"Imported {result.passages} passages, {result.translations} translations,"
            f" and {result.commentaries} commentaries."
        )
    return 0


def import_dictionary_command(
    path: str, code: str, title: str, licence_note: str, actor_email: str
) -> int:
    try:
        # Examine the size before the read.
        if Path(path).stat().st_size > words_service.MAX_FILE_BYTES:
            print("The file is too large.", file=sys.stderr)
            return 1
        data = Path(path).read_bytes()
    except OSError as error:
        print(f"The file cannot be read. {error.strerror}", file=sys.stderr)
        return 1
    with Session(get_engine()) as session:
        actor = session.execute(
            select(User).where(User.email == normalize_email(actor_email))
        ).scalar_one_or_none()
        if actor is None:
            print("The actor user does not exist.", file=sys.stderr)
            return 1
        if not actor.is_active:
            print("The actor user is not active.", file=sys.stderr)
            return 1
        role = writer_role(session, actor)
        if role is None:
            print("The actor needs the role developer or superadmin.", file=sys.stderr)
            return 1
        try:
            count = words_service.import_dictionary(
                session,
                data,
                code=code,
                title=title,
                licence_note=licence_note,
                actor=actor,
                role=role,
            )
        except AppError as error:
            session.rollback()
            print(error.message, file=sys.stderr)
            return 1
        session.commit()
        print(f"Imported {count} entries into the dictionary {code}.")
    return 0


def measure_command(path: str, measure: Measure) -> int:
    """Run a measurement with the cases of a file. Print the report as JSON."""
    with open(path, encoding="utf-8") as handle:
        cases = json.load(handle)["cases"]
    embedder = get_worker_embedder()
    try:
        # The quote check ignores an error of the embedder. A measurement must not.
        load_model()
        with Session(get_engine()) as session:
            report = measure(session, cases, embedder)
    except EmbedError as error:
        print(f"The embedder is not available, so the command stops. {error}", file=sys.stderr)
        return 1
    except NoVectorsError:
        print("The public texts have no embeddings. Wait for the worker.", file=sys.stderr)
        return 1
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    skipped = getattr(report, "semantic_skipped", 0)
    if skipped:
        # The result looks like a low quality, but the cause is the embedder.
        print(
            f"The embedder stopped during the run for {skipped} cases. The result is not complete.",
            file=sys.stderr,
        )
        return 1
    return 0


def _find_writer(session: Session, email: str) -> tuple[User, str] | None:
    """Give the actor and the role that lets them write. Print a message for a different user."""
    actor = session.execute(
        select(User).where(User.email == normalize_email(email))
    ).scalar_one_or_none()
    if actor is None:
        print("The actor user does not exist.", file=sys.stderr)
        return None
    role = writer_role(session, actor) if actor.is_active else None
    if role is None:
        print("The actor needs the role developer or superadmin.", file=sys.stderr)
        return None
    return actor, role


def load_rules_command(path: str, actor_email: str) -> int:
    """Add the rules of a file as drafts. They need the usual review and release."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    with Session(get_engine()) as session:
        writer = _find_writer(session, actor_email)
        if writer is None:
            return 1
        try:
            rows = load_rules(session, data, writer[0])
        except AppError as error:
            print(error.message, file=sys.stderr)
            return 1
        session.commit()
        print(f"Added {len(rows)} draft rules. Each one needs a review and a release.")
    return 0


def load_test_set_command(path: str, name: str, kind: str, actor_email: str) -> int:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    with Session(get_engine()) as session:
        writer = _find_writer(session, actor_email)
        if writer is None:
            return 1
        try:
            row = load_test_set(
                session, data, name=name, kind=kind, actor=writer[0], role=writer[1]
            )
        except AppError as error:
            print(error.message, file=sys.stderr)
            return 1
        session.commit()
        print(f"Added the set {row.name} version {row.version}. It is locked.")
    return 0


def run_test_set_command(name: str, path: str, with_llm: bool) -> int:
    """Run a set, and print the report as JSON. A failed run gives the exit status 1."""
    # The run tells the cases in which the embedding service failed.
    with suppress(EmbedError):
        load_model()
    with Session(get_engine()) as session:
        try:
            run = run_test_set(
                session,
                name,
                path,
                llm=get_llm() if with_llm else None,
                embedder=get_worker_embedder(),
            )
        except AppError as error:
            print(error.message, file=sys.stderr)
            return 1
        session.commit()
        print(json.dumps(report(session, run), ensure_ascii=False, indent=2))
        return 1 if run.status == "failed" else 0


def ocr_benchmark_command(directory: str) -> int:
    """Measure the two OCR engines of the settings. Print the report as JSON."""
    settings = get_settings()
    try:
        report = run_benchmark(Path(directory), [settings.ocr_engine_a, settings.ocr_engine_b])
    except BenchmarkError as error:
        print(f"The benchmark stops. {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def embed_nodes_command() -> int:
    """Add a job for each public node with no embedding. The worker runs it."""
    with Session(get_engine()) as session:
        there = select(NodeEmbedding.version).where(
            NodeEmbedding.node_item_id == Node.item_id, NodeEmbedding.version == Node.version
        )
        nodes = public_nodes(session).where(~there.exists()).order_by(Node.code)
        items = [["node", str(n.item_id), n.version] for n in session.execute(nodes).scalars()]
        if items:
            enqueue(session, "embed_items", {"items": items})
        session.commit()
    print(f"The worker makes the embeddings of {len(items)} items.")
    return 0


def write_questions_command() -> int:
    """Add a job for each rule of the engine with no everyday questions. The worker runs it."""
    with Session(get_engine()) as session:
        rules = rules_to_write(session)
        enqueue_rules(session, rules)
        session.commit()
    print(f"The worker writes the questions of {len(rules)} rules.")
    return 0


def gen_signing_key() -> int:
    path = get_settings().signing_key_path
    try:
        generate_key(path)
    except FileExistsError:
        print(f"A file exists at {path}. The command does not overwrite it.", file=sys.stderr)
        return 1
    print(f"Wrote a new signing key to {path}.")
    return 0


def rebuild_graph_command() -> int:
    """Clear the Neo4j copy and send all the public items."""
    try:
        driver = get_driver()
        if driver is None:
            print("The Neo4j copy is off. Write JG_NEO4J_URL first.", file=sys.stderr)
            return 1
        with Session(get_engine()) as session:
            nodes, links = rebuild(session, driver)
            session.commit()
    # A wrong URL gives a ValueError.
    except (DriverError, Neo4jError, ValueError, TimeoutError) as error:
        print(f"The Neo4j copy is not rebuilt. {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"Sent {nodes} nodes and {links} links to the Neo4j copy.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    superadmin = sub.add_parser("create-superadmin")
    superadmin.set_defaults(role="superadmin", area=None)
    user = sub.add_parser("create-user")
    user.add_argument("--role", required=True)
    user.add_argument("--area")
    for cmd in (superadmin, user):
        cmd.add_argument("--email", required=True)
        cmd.add_argument("--name", required=True)
        cmd.add_argument("--totp-secret", help="only for tests, with JG_ENV=test")
    imp = sub.add_parser("import-texts")
    imp.add_argument("file")
    imp.add_argument("--actor-email", required=True)
    dictionary = sub.add_parser("import-dictionary")
    dictionary.add_argument("file")
    dictionary.add_argument("--code", required=True)
    dictionary.add_argument("--title", required=True)
    dictionary.add_argument("--licence-note", required=True)
    dictionary.add_argument("--actor", required=True, help="the email of the actor")
    sub.add_parser("gen-signing-key")
    sub.add_parser("embed-nodes", help="make the missing embeddings of the public items")
    sub.add_parser("write-questions", help="write the missing everyday questions of the rules")
    sub.add_parser("rebuild-graph", help="clear the Neo4j copy and send all the public items")
    sub.add_parser("ocr-benchmark").add_argument("directory")
    rules = sub.add_parser("load-rules", help="add the rules of a file as drafts")
    rules.add_argument("file")
    rules.add_argument("--actor-email", required=True)
    test_set = sub.add_parser("load-test-set", help="add a locked version of a test set")
    test_set.add_argument("file")
    test_set.add_argument("--name", required=True)
    test_set.add_argument("--kind", required=True, choices=["quote", "engine"])
    test_set.add_argument("--actor-email", required=True)
    run = sub.add_parser("run-test-set", help="run the newest version of a test set")
    run.add_argument("name")
    run.add_argument("--path", default="engine", choices=sorted(PATHS))
    run.add_argument("--no-llm", action="store_true", help="only for the path engine")
    for name in MEASUREMENTS:
        sub.add_parser(name).add_argument("file")
    args = parser.parse_args(argv)
    if args.command == "gen-signing-key":
        return gen_signing_key()
    if args.command == "embed-nodes":
        return embed_nodes_command()
    if args.command == "write-questions":
        return write_questions_command()
    if args.command == "rebuild-graph":
        return rebuild_graph_command()
    if args.command == "ocr-benchmark":
        return ocr_benchmark_command(args.directory)
    if args.command == "import-dictionary":
        return import_dictionary_command(
            args.file, args.code, args.title, args.licence_note, args.actor
        )
    if args.command == "load-rules":
        return load_rules_command(args.file, args.actor_email)
    if args.command == "load-test-set":
        return load_test_set_command(args.file, args.name, args.kind, args.actor_email)
    if args.command == "run-test-set":
        return run_test_set_command(args.name, args.path, not args.no_llm)
    if args.command == "import-texts":
        return import_texts_command(args.file, args.actor_email)
    if args.command in MEASUREMENTS:
        return measure_command(args.file, MEASUREMENTS[args.command])
    return create_user_command(args.email, args.name, args.role, args.area, args.totp_secret)


if __name__ == "__main__":
    sys.exit(main())
