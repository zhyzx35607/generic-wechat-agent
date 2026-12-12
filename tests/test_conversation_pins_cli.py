import subprocess
import sys


def test_cli_help_documents_conversation_pin_and_read_controls_in_chinese():
    result = subprocess.run(
        [sys.executable, "-m", "G4W", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "咨询收件箱" in result.stdout
    assert "置顶／取消置顶" in result.stdout
    assert "标记未读／标记已读" in result.stdout
    assert "刷新后仍会保留" in result.stdout
