from types import SimpleNamespace

from G4W.wechat.commands import CommandRouter, help_text
from G4W.wechat.group_polls import GroupPollStore


def test_group_poll_store_enforces_one_vote_and_scopes_account_and_group(tmp_path):
    path = tmp_path / "group-polls.json"
    store = GroupPollStore(path)
    poll = store.create("account-a", "group-a", "creator", "周末活动", ["徒步", "聚餐"])

    assert poll["id"] == 1
    assert "votes" not in poll
    assert store.cast_vote("account-a", "group-a", 1, "member-a", "2")[0] == "voted"
    assert store.cast_vote("account-a", "group-a", 1, "member-a", "徒步")[0] == "duplicate"
    assert store.cast_vote("account-a", "group-a", 1, "member-b", "3")[0] == "invalid_option"
    assert store.results("account-a", "group-a", 1)["tally"] == [
        {"option": "徒步", "count": 0},
        {"option": "聚餐", "count": 1},
    ]

    other_group = store.create("account-a", "group-b", "creator", "周末活动", ["徒步", "聚餐"])
    other_account = store.create("account-b", "group-a", "creator", "周末活动", ["徒步", "聚餐"])
    assert other_group["id"] == other_account["id"] == 1
    assert store.get("account-b", "group-b", 1) is None
    assert store.get("account-a", "group-a", 1) is not None

    reopened = GroupPollStore(path)
    assert reopened.results("account-a", "group-a", 1)["participant_count"] == 1


def test_group_poll_command_creates_votes_and_formats_results(tmp_path):
    store = GroupPollStore(tmp_path / "group-polls.json")
    service = SimpleNamespace(
        group_polls=store,
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    router = CommandRouter(service)
    binding = {"accountId": "account-a", "senderId": "creator", "groupId": "group-a"}

    created = router.execute(binding, "/投票 周末活动 徒步｜聚餐｜看电影")
    assert "已创建群投票 #1：周末活动" in created
    assert "3. 看电影" in created

    assert "已记录你的投票" in router.execute(binding | {"senderId": "member-a"}, "/投票 1 聚餐")
    duplicate = router.execute(binding | {"senderId": "member-a"}, "/投票 1 徒步")
    assert "已投过此投票" in duplicate

    results = router.execute(binding, "/投票 1")
    assert "徒步 — 0 票" in results
    assert "聚餐 — 1 票" in results
    assert "看电影 — 0 票" in results
    assert "参与人数：1" in results
    assert "仅群聊可用" in router.execute(binding | {"groupId": ""}, "/投票 1")
    assert router.execute(binding, "/投票 nonsense").startswith("用法：/投票")
    assert "/投票 <编号> [选项]" in help_text()
