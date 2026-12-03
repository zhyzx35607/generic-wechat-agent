import json
import os
import subprocess
import sys

from generic_wechat_agent.order_lookup import auto_mapping, preview_csv, reply_for


def test_column_mapping_and_two_identifier_match(tmp_path):
    csv_text = "订单编号,手机号后四位,订单状态,物流信息,下一步\nA1001,4821,运输中,包裹已发出,请留意物流更新\n"
    preview = preview_csv(csv_text)
    assert preview["mapping"]["order_number"] == "订单编号"
    assert preview["count"] == 1

    from generic_wechat_agent.order_lookup import publish_csv

    publish_csv(csv_text, preview["mapping"], tmp_path)
    assert "包裹已发出" in reply_for("查单 A1001 4821", tmp_path)
    assert "未找到匹配订单" in reply_for("查单 A1001 0000", tmp_path)
    assert "未找到匹配订单" in reply_for("查单 A1001 4820", tmp_path)

    unmapped = preview_csv("no.,suffix,phase\nB1,7732,待发货\n")
    assert unmapped["headers"] == ["no.", "suffix", "phase"]
    assert unmapped["errors"]


def test_cli_import_replaces_dataset_from_example(tmp_path):
    env = dict(os.environ, G4W_STATE_DIR=str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-m", "generic_wechat_agent.order_lookup", "import", "examples/order_lookup/orders.csv"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    dataset = json.loads((tmp_path / "order-lookup.json").read_text(encoding="utf-8"))
    assert len(dataset["orders"]) == 3
    assert auto_mapping(["订单号", "手机号后四位", "订单状态"])["status"] == "订单状态"
