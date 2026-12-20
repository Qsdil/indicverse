from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import DB_SESSION, get_engine
from app.errors import AppError, register_error_handlers
from app.modules.audit.routes import router as audit_router
from app.modules.auth.routes import router as auth_router
from app.modules.quote.routes import router as quote_router
from app.modules.register.routes import router as register_router
from app.modules.register.routes import upload_router as upload_router
from app.modules.releases.routes import router as releases_router
from app.modules.releases.service import verify_all_releases
from app.modules.releases.signing import load_private_key
from app.modules.review.routes import router as review_router
from app.modules.texts.routes import router as texts_router
from app.modules.users.routes import router as users_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Fail closed: stop if the signing key is missing. Check all releases before requests."""
    load_private_key()
    with Session(get_engine()) as session:
        verify_all_releases(session)
        session.commit()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="Jnana Graph", lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(audit_router)
    app.include_router(auth_router)
    app.include_router(quote_router)
    app.include_router(register_router)
    app.include_router(releases_router)
    app.include_router(review_router)
    app.include_router(texts_router)
    app.include_router(upload_router)
    app.include_router(users_router)

    @app.get("/api/health")
    def health(session: Session = DB_SESSION) -> dict[str, str]:
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError as error:
            raise AppError(503, "database_unavailable", "The database does not answer.") from error
        return {"status": "ok", "database": "ok"}

    return app
