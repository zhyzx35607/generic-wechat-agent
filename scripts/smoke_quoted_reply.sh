#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
work_dir="$(mktemp -d "${TMPDIR:-/tmp}/g4w-quoted-reply.XXXXXX")"
trap 'rm -rf -- "$work_dir"' EXIT
export PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}"
python "$repo_root/scripts/smoke_quoted_reply.py" --work-dir "$work_dir"
