# kirana-ai image (Stage 10, A3).
#
# Build:  docker build -t kirana-ai:dev kirana-ai/
#
# One image, several processes. The command picks which one runs:
#   (default)                          the API      uvicorn kirana_ai.api:app on :8000
#   python -m kirana_ai.worker         ingest worker (Kafka: kb.documents.v1)
#   python -m kirana_ai.catalog        catalog consumer (Kafka: catalog.v1)
#   python -m kirana_ai.cli <command>  one-off commands (kafka-setup, seed-kb, ...)
#
# Secrets (GEMINI_API_KEY, ...) are never in the image: pass them at run time.

FROM python:3.12-slim
WORKDIR /app

# Dependencies first, read from pyproject.toml. They change rarely, so this slow layer is
# reused when only our code changes. (The package itself isn't installed: config.py finds
# pricing.yaml next to the kirana_ai folder, so the code runs from /app as it is.)
COPY pyproject.toml .
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > requirements.txt \
    && pip install --no-cache-dir -r requirements.txt

# Our code, last: it changes on every edit.
COPY pricing.yaml alembic.ini ./
COPY migrations ./migrations
COPY kb ./kb
COPY kirana_ai ./kirana_ai

# A normal user, not root. It needs a home folder: the reranker caches its model there.
RUN useradd --system --create-home --uid 10001 kirana
USER kirana

# Logs straight to the console (docker logs), not held in Python's buffer.
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app

EXPOSE 8000
CMD ["uvicorn", "kirana_ai.api:app", "--host", "0.0.0.0", "--port", "8000"]
