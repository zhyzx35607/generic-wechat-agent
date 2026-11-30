from concurrent.futures import ThreadPoolExecutor

import pytest

from G4W.agents.tool_policy import PolicyDenied, ToolLevel, ToolPolicy


class Clock:
    now = 200_000

    def __call__(self):
        return self.now


@pytest.fixture
def policy(tmp_path):
    policy = ToolPolicy(tmp_path / "policy.db", clock=Clock())
    yield policy
    policy.close()


@pytest.mark.parametrize("level", ["read_only", "local_write"])
def test_low_risk_explicit_registration(policy, level):
    policy.register("tool", level)
    assert policy.authorize("tool", "run", "step") == ToolLevel(level)
    assert policy.audit()[0]["decision"] == "allowed"


@pytest.mark.parametrize("level", ["external_notify", "destructive"])
@pytest.mark.parametrize("token", [None, "", "approve", 3, "a" * 43, "é" * 43, {"approved": True}])
def test_untrusted_approval_data_never_grants_authority(policy, level, token):
    policy.register("tool", level)
    with pytest.raises(PolicyDenied, match="approval_required"):
        policy.authorize("tool", "run", "step", approval=token)
    assert policy.audit()[-1]["reason"] == "approval_required"
    assert "approval" not in policy.audit()[-1]


@pytest.mark.parametrize(("tool", "run", "step"), [
    ("other", "run", "step"), ("tool", "other", "step"), ("tool", "run", "other"),
])
def test_approval_is_bound_to_tool_run_and_step(policy, tool, run, step):
    policy.register("tool", "destructive")
    policy.register("other", "destructive")
    token = policy.issue_approval("tool", "run", "step")
    with pytest.raises(PolicyDenied, match="approval_required"):
        policy.authorize(tool, run, step, approval=token)
    assert policy.authorize("tool", "run", "step", approval=token) == ToolLevel.DESTRUCTIVE
    with pytest.raises(PolicyDenied, match="approval_required"):
        policy.authorize("tool", "run", "step", approval=token)
    assert [event["decision"] for event in policy.audit()] == ["denied", "allowed", "denied"]


@pytest.mark.parametrize("ttl", [0, -1, float("inf"), float("nan"), True, "5"])
def test_bad_approval_ttl(policy, ttl):
    policy.register("tool", "destructive")
    with pytest.raises(ValueError):
        policy.issue_approval("tool", "run", "step", ttl=ttl)


@pytest.mark.parametrize("quota", [-1, 2.5, True, "2"])
def test_bad_daily_quota(policy, quota):
    with pytest.raises(ValueError):
        policy.register("tool", "destructive", daily_quota=quota)
    assert policy.level("tool") is None


def test_token_expiration_is_exclusive(policy):
    policy.register("tool", "destructive")
    token = policy.issue_approval("tool", "run", "step", ttl=1)
    policy.clock.now += 1
    with pytest.raises(PolicyDenied, match="approval_required"):
        policy.authorize("tool", "run", "step", approval=token)


def test_level_change_revokes_approvals(policy):
    policy.register("tool", "external_notify")
    token = policy.issue_approval("tool", "run", "step")
    policy.register("tool", "destructive")
    with pytest.raises(PolicyDenied, match="approval_required"):
        policy.authorize("tool", "run", "step", approval=token)


def test_unknown_tool_fails_closed(policy):
    with pytest.raises(ValueError):
        policy.issue_approval("ghost", "run", "step")
    with pytest.raises(PolicyDenied, match="unregistered_tool"):
        policy.authorize("ghost", "run", "step")
    assert policy.audit()[0]["level"] is None


@pytest.mark.parametrize(("level", "limit"), [("external_notify", 10), ("destructive", 3)])
def test_default_quotas_persist_across_instances_and_roll_over(tmp_path, level, limit):
    path = tmp_path / "policy.db"
    clock = Clock()
    first = ToolPolicy(path, clock=clock)
    first.register("tool", level)
    for i in range(limit):
        token = first.issue_approval("tool", "run", str(i))
        first.authorize("tool", "run", str(i), approval=token)
    next_token = first.issue_approval("tool", "run", "next", ttl=86401)
    first.close()
    second = ToolPolicy(path, clock=clock)
    with pytest.raises(PolicyDenied, match="quota_exhausted"):
        second.authorize("tool", "run", "next", approval=next_token)
    clock.now += 86400
    assert second.authorize("tool", "run", "next", approval=next_token) == level
    second.close()


def test_concurrent_authorization_cannot_overrun_quota(tmp_path):
    path = tmp_path / "policy.db"
    clock = Clock()
    policy = ToolPolicy(path, clock=clock)
    policy.register("publish", "external_notify", daily_quota=1)
    tokens = {str(i): policy.issue_approval("publish", "run", str(i)) for i in range(12)}

    def attempt(step):
        separate = ToolPolicy(path, clock=clock)
        try:
            separate.authorize("publish", "run", step, approval=tokens[step])
            return "allowed"
        except PolicyDenied as error:
            return error.reason
        finally:
            separate.close()

    with ThreadPoolExecutor(6) as executor:
        decisions = list(executor.map(attempt, tokens))
    assert decisions.count("allowed") == 1
    assert decisions.count("quota_exhausted") == 11
    assert len(policy.audit()) == 12
    policy.close()
