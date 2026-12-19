"""通过真实 G4WService 与本地 iLink 协议端验证会话查找上下文展开。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

import smoke_wechat_conversation_search as replay_support


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-search-context-") as temporary_directory:
        result = replay_support.replay(Path(temporary_directory), include_context=True)
    result["smoke"] = "wechat_search_context"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
