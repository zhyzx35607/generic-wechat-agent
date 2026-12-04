#!/usr/bin/env bash
set -euo pipefail
workspace_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHONPATH="$workspace_root${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m generic_wechat_agent.faq_handoff.smoke "$@"
