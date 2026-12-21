#!/usr/bin/env python3
"""运行离线群聊待办首次体验入口。"""

from __future__ import annotations

import importlib
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
raise SystemExit(importlib.import_module("G4W.wechat.first_run_demo").main())
