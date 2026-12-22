import argparse
import getpass
import json
import sys
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.errors import AppError
from app.modules.auth.models import User
from app.modules.auth.service import create_user, normalize_email
from app.modules.auth.totp import encrypt_secret
from app.modules.releases.signing import generate_key
from app.modules.search.embed import Embedder, EmbedError, get_worker_embedder, load_model
from app.modules.testing.quote_set import QuoteSetReport, run_quote_set
from app.modules.testing.semantic import NoVectorsError, SemanticReport, measure_semantic
from app.modules.texts.importer import import_texts
from app.modules.users.service import validate_roles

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
        result = import_texts(session, data, actor)
        session.commit()
        print(f"Imported {result.passages} passages and {result.translations} translations.")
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
    sub.add_parser("gen-signing-key")
    for name in MEASUREMENTS:
        sub.add_parser(name).add_argument("file")
    args = parser.parse_args(argv)
    if args.command == "gen-signing-key":
        return gen_signing_key()
    if args.command == "import-texts":
        return import_texts_command(args.file, args.actor_email)
    if args.command in MEASUREMENTS:
        return measure_command(args.file, MEASUREMENTS[args.command])
    return create_user_command(args.email, args.name, args.role, args.area, args.totp_secret)


if __name__ == "__main__":
    sys.exit(main())
