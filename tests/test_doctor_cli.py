import json
import os
import subprocess
import sys
from pathlib import Path


def test_doctor_cli_runs_without_ga_runtime(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    workspace_root = tmp_path / "workspace"
    state_dir = tmp_path / "state"
    environment = dict(os.environ)
    environment.pop("G4W_ACCOUNT_ID", None)
    environment["G4W_WORKSPACE_ROOT"] = str(workspace_root)
    environment["G4W_STATE_DIR"] = str(state_dir)

    result = subprocess.run(
        [sys.executable, "-m", "G4W", "doctor"],
        cwd=repo_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    report = json.loads(result.stdout)
    assert report["stateDir"] == str(state_dir.resolve())
    assert {"ok", "accountError", "modelError", "capabilities", "workers"} <= report.keys()
    assert "未配置微信机器人账号" in report["accountError"]
    assert "python -m G4W login" in report["accountError"]
    assert "python -m G4W start" in report["accountError"]
