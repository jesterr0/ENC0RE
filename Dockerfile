# One image for both processes: `web` (default) and `worker`.

# --- frontend build ---------------------------------------------------------
FROM node:26-slim AS frontend
RUN npm install -g pnpm@11.10.0
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm run build

# --- user guide (served at ENC0RE_DOCS_PATH when set) -------------------------
FROM python:3.13.18-slim-trixie AS docs
RUN pip install --no-cache-dir zensical==0.1.6
WORKDIR /src
COPY zensical.toml ./
COPY docs/ ./docs/
RUN zensical build --clean

# --- backend ----------------------------------------------------------------
FROM python:3.13.18-slim-trixie AS runtime
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates libpq5 tzdata \
    && rm -rf /var/lib/apt/lists/* \
        /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13 \
        /usr/local/lib/python3.13/ensurepip \
        /usr/local/lib/python3.13/site-packages/pip \
        /usr/local/lib/python3.13/site-packages/pip-*.dist-info
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    ENC0RE_FRONTEND_DIR=/app/frontend \
    ENC0RE_DOCS_DIR=/app/docs \
    ENC0RE_MEDIA_DIR=/data/media

ENV UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3
WORKDIR /app/backend

FROM runtime AS backend-build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev libpq-dev \
    && rm -rf /var/lib/apt/lists/*
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --extra native --no-install-project
COPY backend/src/ ./src/
RUN uv sync --frozen --no-dev --extra native

FROM runtime AS app
COPY --from=backend-build /opt/venv /opt/venv
COPY --from=backend-build /app/backend /app/backend
COPY --from=frontend /src/frontend/build /app/frontend
COPY --from=docs /src/site /app/docs
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
COPY scripts/third_party_notices.py /tmp/third_party_notices.py
RUN python /tmp/third_party_notices.py > /app/python-third-party-notices.md
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
# /data/ext: a writable place for extensions' own files; mount a volume there
# (docs/extensions/deploying.md).
RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && useradd --system --uid 10001 enc0re \
    && mkdir -p /data/media /data/ext && chown enc0re /data/media /data/ext
USER enc0re

ARG ENC0RE_BUILD_REVISION
ARG ENC0RE_BUILD_MODIFIED=0
ENV ENC0RE_BUILD_REVISION=${ENC0RE_BUILD_REVISION} \
    ENC0RE_BUILD_MODIFIED=${ENC0RE_BUILD_MODIFIED}

EXPOSE 8080
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["web"]
