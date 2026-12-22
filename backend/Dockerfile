# Targets: "test" runs the tests that need the program tesseract. The last target is the
# application. Docker builds it if you give no target.
FROM python:3.12-slim AS base
# Debian has the script data as "Devanagari". The official Tesseract name is "script/Devanagari".
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-san tesseract-ocr-hin tesseract-ocr-eng \
        tesseract-ocr-script-deva \
    && rm -rf /var/lib/apt/lists/* \
    && cd /usr/share/tesseract-ocr/5/tessdata \
    && mkdir -p script \
    && ln -s ../Devanagari.traineddata script/Devanagari.traineddata
WORKDIR /app

FROM base AS build
RUN pip install --no-cache-dir uv==0.13.16
COPY pyproject.toml uv.lock .python-version ./
# UV_SYSTEM_CERTS: use the certificates of the system. UV_NO_CACHE: keep no package cache.
RUN UV_SYSTEM_CERTS=1 UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev

FROM build AS test
RUN UV_SYSTEM_CERTS=1 UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never uv sync --frozen
COPY alembic.ini ./
COPY app ./app
COPY migrations ./migrations
COPY seed ./seed
COPY tests ./tests
ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# These tests need no database. The build fails if tesseract is missing or if a test fails.
RUN tesseract --version && pytest -p no:cacheprovider -v -rs -m tesseract

FROM base
# The volume /data gets the owner and the mode of this directory at its first use.
# The api and the worker use the same user, because each stored file has mode 0600.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin jnana \
    && install -d -o jnana -g jnana -m 0700 /data /data/files /data/keys
COPY --from=build /app/.venv ./.venv
COPY alembic.ini ./
COPY app ./app
COPY migrations ./migrations
COPY seed ./seed
ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER jnana
EXPOSE 8000
# With exec, uvicorn gets the stop signal from Docker.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
