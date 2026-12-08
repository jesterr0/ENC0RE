#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
	printf 'Usage: %s /path/to/test-stack [branch-or-tag]\n' "$0" >&2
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

build_dir="$core_dir"
if [[ $# -eq 2 ]]; then
	origin="$(git -C "$core_dir" remote get-url origin)"
	build_dir="$(mktemp -d)"
	trap 'rm -rf -- "$build_dir"' EXIT
	git -C "$core_dir" clone --depth 1 --single-branch --branch "$2" -- "$origin" "$build_dir"
fi

revision="$(git -C "$build_dir" rev-parse HEAD)"
changes="$(git -C "$build_dir" status --porcelain)"
modified=0
if [[ -n "$changes" ]]; then
	modified=1
fi

printf 'Building Core at %s\n' "$revision"
docker build -t "$ENC0RE_IMAGE" \
	--build-arg "ENC0RE_BUILD_REVISION=$revision" \
	--build-arg "ENC0RE_BUILD_MODIFIED=$modified" \
	"$build_dir"
docker compose build
printf '\nImages built. Start or update the test stack from %s when ready:\n' "$PWD"
printf '  ENC0RE_IMAGE=%s GROUP_IMAGE=%s docker compose up -d\n' "$ENC0RE_IMAGE" "$GROUP_IMAGE"
