import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from anyio import to_thread
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import DB_SESSION, get_engine
from app.errors import AppError, register_error_handlers
from app.modules.audit.routes import router as audit_router
from app.modules.auth.routes import router as auth_router
from app.modules.bin.routes import notifications_router
from app.modules.bin.routes import router as bin_router
from app.modules.engine.routes import router as engine_router
from app.modules.forge.routes import router as forge_router
from app.modules.intake.routes import router as intake_router
from app.modules.knowledge.routes import links_router, updates_router
from app.modules.knowledge.routes import router as knowledge_router
from app.modules.ocr.routes import router as ocr_router
from app.modules.questions.routes import router as questions_router
from app.modules.quote.routes import router as quote_router
from app.modules.register.routes import router as register_router
from app.modules.register.routes import upload_router as upload_router
from app.modules.releases.routes import router as releases_router
from app.modules.releases.service import verify_all_releases
from app.modules.releases.signing import load_private_key
from app.modules.review.routes import router as review_router
from app.modules.search.embed import load_model
from app.modules.search.keyindex import public_keys
from app.modules.search.loader import ModelLoader
from app.modules.study.routes import router as study_router
from app.modules.texts.models import Passage, Translation
from app.modules.texts.routes import router as texts_router
from app.modules.users.routes import router as users_router
from app.modules.words.routes import router as words_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Fail closed: stop if the signing key is missing. Check all releases before requests."""
    load_private_key()
    to_thread.current_default_thread_limiter().total_tokens = get_settings().api_threads
    with Session(get_engine()) as session:
        verify_all_releases(session)
        session.commit()
        # Without this, the first request waits for the keys of all the texts.
        for column in (Passage.key_slp1, Translation.key_norm):
            public_keys(session, column)
    loader = ModelLoader(load_model)
    app.state.model_loader = loader
    loader.start()
    yield
    loader.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="Jnana Graph", lifespan=lifespan)
    app.state.request_slots = asyncio.Semaphore(get_settings().api_threads)
    app.state.quote_slots = asyncio.Semaphore(max(1, get_settings().api_threads // 2))
    app.state.ask_slots = asyncio.Semaphore(max(1, get_settings().api_threads // 4))
    register_error_handlers(app)
    app.include_router(audit_router)
    app.include_router(auth_router)
    app.include_router(bin_router)
    app.include_router(notifications_router)
    app.include_router(engine_router)
    app.include_router(forge_router)
    app.include_router(intake_router)
    app.include_router(knowledge_router)
    app.include_router(links_router)
    app.include_router(updates_router)
    app.include_router(ocr_router)
    app.include_router(quote_router)
    app.include_router(register_router)
    app.include_router(releases_router)
    app.include_router(review_router)
    app.include_router(study_router)
    app.include_router(questions_router)
    app.include_router(texts_router)
    app.include_router(upload_router)
    app.include_router(users_router)
    app.include_router(words_router)

    @app.get("/api/health")
    def health(session: Session = DB_SESSION) -> dict[str, str]:
        try:
            session.execute(text("SELECT 1"))
        except SQLAlchemyError as error:
            raise AppError(503, "database_unavailable", "The database does not answer.") from error
        return {"status": "ok", "database": "ok"}

    return app
