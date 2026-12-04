from datetime import date

import pytest

from generic_wechat_agent.faq_handoff import FAQCatalog


def test_faq_publish_match_edit_archive_and_effective_date(tmp_path):
    catalog = FAQCatalog(tmp_path)
    entry = catalog.create_entry({
        "category": "营业信息",
        "question": "营业时间是什么？",
        "keywords": ["营业时间", "几点开门"],
        "answer": "每天 9:00 至 18:00。",
        "source_url": "https://example.com/hours",
        "effective_date": date.today().isoformat(),
    })
    assert catalog.match("请问几点开门？")["confidence"] == "none"
    assert catalog.publish_entry(entry["id"])["status"] == "published"

    matched = catalog.match("请问几点开门？")
    assert matched["confidence"] == "high"
    assert matched["faq"]["answer"] == "每天 9:00 至 18:00。"

    edited = catalog.edit_entry(entry["id"], {"answer": "每天 10:00 至 19:00。"})
    assert edited["status"] == "published"
    assert catalog.match("营业时间")["faq"]["answer"] == "每天 10:00 至 19:00。"
    assert catalog.archive_entry(entry["id"])["status"] == "archived"
    assert catalog.match("营业时间")["confidence"] == "none"
    assert catalog.edit_entry(entry["id"], {"answer": "工作日 9:00 至 18:00。"})["status"] == "draft"
    assert catalog.publish_entry(entry["id"])["status"] == "published"
    assert catalog.match("营业时间")["faq"]["answer"] == "工作日 9:00 至 18:00。"

    future = catalog.create_entry({
        "category": "服务",
        "question": "如何预约？",
        "keywords": ["预约服务"],
        "answer": "请联系客服预约。",
        "source_url": "https://example.com/booking",
        "effective_date": "2999-01-01",
    })
    catalog.publish_entry(future["id"])
    future_match = catalog.match("如何预约？")
    assert future_match["confidence"] == "low"
    assert future_match["faq"]["category"] == "营业信息"


def test_faq_import_csv_as_drafts_and_low_confidence_is_returned(tmp_path):
    catalog = FAQCatalog(tmp_path)
    imported = catalog.import_entries(
        "category,question,keywords,answer,source_url,effective_date\n"
        "售后,如何退货？,退货|退款,请查看退货说明。"
        ",https://example.com/returns,2025-01-01\n"
    )
    assert len(imported) == 1
    assert imported[0]["status"] == "draft"
    catalog.publish_entry(imported[0]["id"])
    low = catalog.match("请问哪里有停车位？")
    assert low["confidence"] == "low"
    assert low["faq"]["category"] == "售后"

    with pytest.raises(ValueError):
        catalog.import_entries([
            {
                "category": "有效条目", "question": "如何联系？", "answer": "电话咨询。",
                "source_url": "https://example.com/contact", "effective_date": "2025-01-01",
            },
            {"category": "缺字段"},
        ])
    assert len(catalog.list_entries()) == 1
