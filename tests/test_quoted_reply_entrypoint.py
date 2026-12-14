from scripts.smoke_quoted_reply import replay


def test_real_service_entrypoint_replays_quoted_and_plain_messages(tmp_path):
    result = replay(tmp_path)

    assert [item["messageId"] for item in result["cases"]] == [
        "readable", "unreadable", "quote-only", "ordinary",
    ]
    assert result["sessionInputs"] == 3
    assert result["outboundMessages"] == 4
    assert result["modelCalls"] == 0
