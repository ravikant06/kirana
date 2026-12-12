# kirana-rca image: one image, several commands (R0: `rca check`; later `rca`, api, worker, mcp).
#
#   docker build -t kirana-rca:dev kirana-rca/
#
# Two stages: dependencies are installed from the lockfile in a builder stage, and only the
# finished virtual environment is copied into the runtime image (no uv, no build tools there).

FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, from the lockfile only: this slow layer is reused when only our code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# Our code, then install the project itself into the same environment.
COPY README.md alembic.ini ./
COPY src ./src
COPY migrations ./migrations
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
# A normal user, not root.
RUN useradd --system --uid 10001 rca
WORKDIR /app
COPY --from=build --chown=rca:rca /app /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 RCA_ENV=cluster
USER rca
ENTRYPOINT ["rca"]
CMD ["check"]
