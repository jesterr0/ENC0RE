#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
	printf 'Usage: %s /path/to/test-stack\n' "$0" >&2
	exit 2
fi

core_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$1"

if [[ ! -f .env ]]; then
	printf 'Configure the extension test stack in %s/.env first.\n' "$PWD" >&2
	exit 1
fi

export BUILDX_BUILDER=default
export ENC0RE_IMAGE=enc0re:local
export GROUP_IMAGE=enc0re-extensions:local

docker build -t "$ENC0RE_IMAGE" "$core_dir"
docker compose build
docker compose up -d
docker compose ps
