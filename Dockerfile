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
FROM python:3.15.3-slim-trixie AS docs
RUN pip install --no-cache-dir zensical==0.1.6
WORKDIR /src
COPY zensical.toml ./
COPY docs/ ./docs/
RUN zensical build --clean

# --- core -------------------------------------------------------------------
FROM rust:1.100-slim-trixie AS core
# The licenses of every crate in the binary (THIRD_PARTY_NOTICES.md).
RUN cargo install --locked --features cli cargo-about@0.9.3
WORKDIR /src/core
# Dependencies first, so a source change doesn't rebuild them.
COPY core/Cargo.toml core/Cargo.lock ./
RUN mkdir src && echo "fn main() {}" > src/main.rs \
    && cargo build --release --locked \
    && rm -rf src
COPY core/ ./
# The migrations are embedded at compile time; touch so cargo rebuilds the crate.
RUN touch src/main.rs \
    && cargo build --release --locked \
    && cargo about generate --locked about.hbs -o /src/rust-third-party-licenses.html

FROM debian:trixie-slim AS app
# tzdata: the group settings list the system's time zones.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV ENC0RE_FRONTEND_DIR=/app/frontend \
    ENC0RE_DOCS_DIR=/app/docs \
    ENC0RE_MEDIA_DIR=/data/media

COPY --from=core /src/core/target/release/enc0re /usr/local/bin/enc0re
COPY --from=frontend /src/frontend/build /app/frontend
COPY --from=docs /src/site /app/docs
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
COPY --from=core /src/rust-third-party-licenses.html /app/
RUN useradd --system --uid 10001 enc0re \
    && mkdir -p /data/media && chown enc0re /data/media
USER enc0re
WORKDIR /app

ARG ENC0RE_BUILD_REVISION
ARG ENC0RE_BUILD_MODIFIED=0
ENV ENC0RE_BUILD_REVISION=${ENC0RE_BUILD_REVISION} \
    ENC0RE_BUILD_MODIFIED=${ENC0RE_BUILD_MODIFIED}

EXPOSE 8080
# `enc0re web` and `enc0re worker` apply migrations before starting
# (serialized by an advisory lock, so both can start together).
ENTRYPOINT ["enc0re"]
CMD ["web"]
