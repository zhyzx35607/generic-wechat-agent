import asyncio

import pytest

from G4W.agents.dag_orchestrator import DAGOrchestrator, Step
from G4W.agents.tool_policy import ToolPolicy


@pytest.fixture
def bundle(tmp_path):
    tools = {
        "echo": async_echo,
        "join": async_join,
        "fail_once": FailOnce(),
        "publish": async_echo,
        "erase": async_echo,
    }
    policy = ToolPolicy(tmp_path / "dag.db")
    for name, level in (("echo", "read_only"), ("join", "read_only"), ("fail_once", "read_only"),
                        ("publish", "external_notify"), ("erase", "destructive")):
        policy.register(name, level, daily_quota=20 if level == "external_notify" else 10 if level == "destructive" else None)
    dag = DAGOrchestrator(tmp_path / "dag.db", tools, policy=policy, max_workers=2)
    yield dag
    dag.close()
    policy.close()


async def async_echo(value):
    await asyncio.sleep(0)
    return {"value": value}


async def async_join(left, right):
    await asyncio.sleep(0)
    return [left, right]


class FailOnce:
    def __init__(self):
        self.calls = 0

    async def __call__(self, value):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("private exception text")
        return value


def test_linear_dag_and_snapshot(bundle):
    run = bundle.submit([Step("first", "echo", {"value": 2}), Step("second", "join",
        {"left": 5, "right": 6}, ("first",))])
    snapshot = asyncio.run(bundle.run(run))
    assert snapshot["status"] == "succeeded"
    assert snapshot["steps"][1]["result"] == [5, 6]
    assert snapshot["steps"][1]["attempts"] == 1
    assert snapshot["steps"][1]["depends_on"] == ["first"]
    assert bundle.snapshot() == [snapshot]


def test_results_pass_only_direct_dependency_mapping(tmp_path):
    seen = []

    async def first():
        return {"value": 42}

    async def second(*, context):
        seen.append(dict(context.results))
        return context.run_id, context.step_id, list(context.results)

    policy = ToolPolicy(tmp_path / "x.db")
    policy.register("first", "read_only")
    policy.register("second", "read_only")
    dag = DAGOrchestrator(tmp_path / "x.db", {"first": first, "second": second}, policy=policy)
    run_id = dag.submit([Step("a", "first"), Step("b", "second", depends_on=("a",))])
    output = asyncio.run(dag.run(run_id))
    assert output["status"] == "succeeded"
    assert seen == [{"a": {"value": 42}}]
    dag.close()
    policy.close()


def test_independent_steps_run_concurrently(tmp_path):
    clock = {"active": 0, "maximum": 0}

    async def track(value):
        clock["active"] += 1
        clock["maximum"] = max(clock["maximum"], clock["active"])
        await asyncio.sleep(0.03)
        clock["active"] -= 1
        return value

    policy = ToolPolicy(tmp_path / "x.db")
    policy.register("track", "read_only")
    dag = DAGOrchestrator(tmp_path / "x.db", {"track": track}, policy=policy, max_workers=3)
    steps = [Step(str(i), "track", {"value": i}) for i in range(8)]
    output = asyncio.run(dag.run(dag.submit(steps)))
    assert output["status"] == "succeeded"
    assert clock["maximum"] == 3
    dag.close()
    policy.close()


@pytest.mark.parametrize("steps", [
    [], [Step("a", "missing")], [Step("a", "x"), Step("a", "x")],
    [Step("", "x")], [Step("a", "")], [Step("a", "x", depends_on=("missing",))],
    [Step("a", "x", depends_on=("a",))],
    [Step("a", "x", depends_on=("b",)), Step("b", "x", depends_on=("a",))],
    [Step("a", "x", depends_on=("b", "b")), Step("b", "x")],
    [Step("a", "x", retries=-1)],
    [Step("a", "x", retries=True)],
    [Step("a", "x", timeout=0)],
    [Step("a", "x", timeout=True)],
    [Step("a", "x", timeout=float("inf"))],
    [Step("a", "x", args={"context": "forged"})],
    [Step("a", "x", args={2: "bad"})],
    [Step("a", "x", args={"bad": float("nan")})],
    [Step("a", "x", depends_on="b")],
])
def test_invalid_workflows_rejected_synchronously(tmp_path, steps):
    async def x():
        return True
    dag = DAGOrchestrator(tmp_path / "x.db", {"x": x})
    if steps and steps[0].tool != "missing":
        dag.tools = {**dag.tools, "missing": x}
        dag._takes_context["missing"] = False
    with pytest.raises(ValueError):
        dag.submit(steps)
    assert dag.snapshot() == []
    dag.close()


@pytest.mark.parametrize("workers", [0, -1, 1.0, True])
def test_invalid_concurrency_is_rejected(tmp_path, workers):
    with pytest.raises(ValueError):
        DAGOrchestrator(tmp_path / "x.db", {}, max_workers=workers)


def test_retry_preserves_previous_state(bundle):
    retry_tool = bundle.tools["fail_once"]
    run = bundle.submit([Step("retry", "fail_once", {"value": 8}, retries=1)])
    output = asyncio.run(bundle.run(run))
    assert output["status"] == "succeeded"
    assert output["steps"][0]["attempts"] == 2
    assert output["steps"][0]["result"] == 8
    assert output["steps"][0]["error"] is None
    assert retry_tool.calls == 2


def test_exhausted_retry_and_dependent_block(tmp_path):
    async def fail():
        raise RuntimeError("don't expose this")
    async def then():
        return "should not execute"
    policy = ToolPolicy(tmp_path / "x.db")
    policy.register("fail", "read_only")
    policy.register("then", "read_only")
    dag = DAGOrchestrator(tmp_path / "x.db", {"fail": fail, "then": then}, policy=policy)
    run = dag.submit([Step("a", "fail", retries=2), Step("b", "then", depends_on=("a",))])
    output = asyncio.run(dag.run(run))
    assert output["status"] == "failed"
    assert [(s["status"], s["attempts"], s["error"]) for s in output["steps"]] == [
        ("failed", 3, "RuntimeError"), ("blocked", 0, "dependency_failed")]
    dag.close()
    policy.close()


def test_timeout_and_retry(bundle):
    class Slow:
        count = 0
        async def __call__(self):
            self.count += 1
            if self.count == 1:
                await asyncio.sleep(.05)
            return self.count

    slow = Slow()
    bundle.tools = {**bundle.tools, "slow": slow}
    bundle._takes_context["slow"] = False
    bundle.policy.register("slow", "read_only")
    run = bundle.submit([Step("a", "slow", retries=1, timeout=.005)])
    output = asyncio.run(bundle.run(run))
    assert output["status"] == "succeeded"
    assert output["steps"][0]["attempts"] == 2


@pytest.mark.parametrize("tool_name,level", [("publish", "external_notify"), ("erase", "destructive")])
def test_high_risk_pauses_until_run_step_scoped_approval(bundle, tool_name, level):
    run = bundle.submit([Step("risky", tool_name, {"value": 4})])
    before = asyncio.run(bundle.run(run))
    assert before["status"] == "awaiting_approval"
    assert before["steps"][0]["status"] == "awaiting_approval"
    token = bundle.policy.issue_approval(tool_name, run, "risky")
    bundle.approve(run, "risky", token)
    after = asyncio.run(bundle.run(run))
    assert after["status"] == "succeeded"
    assert after["steps"][0]["result"] == {"value": 4}


def test_policy_approval_for_actual_async_tool(tmp_path):
    calls = []
    async def publish(value):
        calls.append(value)
        return {"delivered": value}
    policy = ToolPolicy(tmp_path / "x.db")
    policy.register("publish", "external_notify")
    dag = DAGOrchestrator(tmp_path / "x.db", {"publish": publish}, policy=policy)
    run = dag.submit([Step("s", "publish", {"value": "ok"})])
    assert asyncio.run(dag.run(run))["status"] == "awaiting_approval"
    assert calls == []
    token = policy.issue_approval("publish", run, "s")
    dag.approve(run, "s", token)
    result = asyncio.run(dag.run(run))
    assert result["status"] == "succeeded"
    assert calls == ["ok"]
    dag.close()
    policy.close()


def test_deny_unknown_tools_even_when_tool_adapter_exists(tmp_path):
    async def do():
        return "ran"
    dag = DAGOrchestrator(tmp_path / "x.db", {"do": do})
    run = dag.submit([Step("s", "do")])
    result = asyncio.run(dag.run(run))
    assert result["status"] == "failed"
    assert result["steps"][0]["error"] == "unregistered_tool"
    dag.close()


def test_cancel_propagates_to_active_child_and_persists(bundle):
    started = asyncio.Event()
    stopped = asyncio.Event()
    async def wait():
        started.set()
        try:
            await asyncio.sleep(5)
        finally:
            stopped.set()
    bundle.tools = {**bundle.tools, "wait": wait}
    bundle._takes_context["wait"] = False
    bundle.policy.register("wait", "read_only")
    run = bundle.submit([Step("sleep", "wait")])

    async def scenario():
        execution = asyncio.create_task(bundle.run(run))
        await started.wait()
        assert bundle.cancel(run)
        await asyncio.wait_for(stopped.wait(), 1)
        return await execution
    output = asyncio.run(scenario())
    assert output["status"] == "cancelled"
    assert output["steps"][0]["status"] == "cancelled"
    assert not bundle.cancel(run)


def test_durable_resume_retries_read_only_pending_step(tmp_path):
    async def work():
        return "done"
    path = tmp_path / "persistent.db"
    policy = ToolPolicy(path)
    policy.register("work", "read_only")
    dag = DAGOrchestrator(path, {"work": work}, policy=policy)
    run = dag.submit([Step("a", "work")])
    # Model a worker crash before the step has any side effects.
    with dag._db:
        dag._db.execute("UPDATE dag_runs SET status='running',owner='dead',lease_until=0 WHERE id=?", (run,))
        dag._db.execute("UPDATE dag_steps SET status='running',attempts=1 WHERE run_id=?", (run,))
    assert dag.recover() == [run]
    dag.close()
    policy.close()
    policy2 = ToolPolicy(path)
    dag2 = DAGOrchestrator(path, {"work": work}, policy=policy2)
    assert asyncio.run(dag2.run(run))["status"] == "succeeded"
    assert dag2.snapshot(run)["steps"][0]["attempts"] == 1
    dag2.close()
    policy2.close()


def test_durable_resume_does_not_replay_effecting_step(tmp_path):
    async def send():
        pytest.fail("effecting action was replayed")
    path = tmp_path / "persistent.db"
    policy = ToolPolicy(path)
    policy.register("send", "external_notify")
    dag = DAGOrchestrator(path, {"send": send}, policy=policy)
    run = dag.submit([Step("a", "send")])
    with dag._db:
        dag._db.execute("UPDATE dag_runs SET status='running',owner='dead',lease_until=0 WHERE id=?", (run,))
        dag._db.execute("UPDATE dag_steps SET status='running',attempts=1,effect_level='external_notify' WHERE run_id=?", (run,))
    dag.close()
    policy2 = ToolPolicy(path)
    dag2 = DAGOrchestrator(path, {"send": send}, policy=policy2)
    assert asyncio.run(dag2.run(run))["status"] == "failed"
    assert dag2.snapshot(run)["steps"][0]["error"] == "interrupted_effect_requires_review"
    dag2.close()
    policy2.close()


def test_lease_prevents_concurrent_run_claim(bundle):
    run = bundle.submit([Step("a", "echo", {"value": 1})])
    with bundle._db:
        bundle._db.execute(
            "UPDATE dag_runs SET status='running', owner='live', lease_until=9999999999 WHERE id=?", (run,)
        )
    assert bundle.recover() == []
    assert asyncio.run(bundle.run(run))["status"] == "running"
    bundle.cancel(run)


def test_local_write_crash_fails_closed_and_resume_can_operator_reset(tmp_path):
    async def write():
        return True
    path = tmp_path / "persistent.db"
    policy = ToolPolicy(path)
    policy.register("write", "local_write")
    dag = DAGOrchestrator(path, {"write": write}, policy=policy)
    run = dag.submit([Step("s", "write")])
    with dag._db:
        dag._db.execute("UPDATE dag_runs SET status='running',owner='dead',lease_until=0 WHERE id=?", (run,))
        dag._db.execute("UPDATE dag_steps SET status='running',attempts=1,effect_level='local_write' WHERE run_id=?", (run,))
    dag.close()
    policy2 = ToolPolicy(path)
    dag2 = DAGOrchestrator(path, {"write": write}, policy=policy2)
    assert asyncio.run(dag2.run(run))["status"] == "failed"
    dag2.close()
    policy2.close()


def test_policy_change_after_checkpoint_cannot_execute_at_a_new_level(bundle, monkeypatch):
    authorize = bundle.policy.authorize

    def change_policy(tool, *args, **kwargs):
        bundle.policy.register(tool, "local_write")
        return authorize(tool, *args, **kwargs)

    monkeypatch.setattr(bundle.policy, "authorize", change_policy)
    run_id = bundle.submit([Step("emit", "echo", {"value": 42})])
    output = asyncio.run(bundle.run(run_id))
    assert output["status"] == "failed"
    assert output["steps"][0]["error"] == "policy_changed"
    assert output["steps"][0]["attempts"] == 0
    assert bundle.policy.audit()[-1]["decision"] == "denied"


def test_forget_scrubs_completed_payloads_and_cancels_pending_runs(bundle):
    old = bundle.submit([Step("echo", "echo", {"value": "Sensitive Café"})])
    pending = bundle.submit([Step("echo", "echo", {"value": {"SENSITIVE CAFÉ": "value"}})])
    keep = bundle.submit([Step("echo", "echo", {"value": "retained"})])
    assert asyncio.run(bundle.run(old))["status"] == "succeeded"
    assert bundle.forget("sensitive café") == 2
    assert bundle.snapshot(old)["steps"][0]["args"] == {}
    assert bundle.snapshot(old)["steps"][0]["result"] is None
    assert bundle.snapshot(pending)["status"] == "cancelled"
    assert asyncio.run(bundle.run(keep))["steps"][0]["result"] == {"value": "retained"}


def test_forget_preserves_the_active_erasure_checkpoint(tmp_path):
    policy = ToolPolicy(tmp_path / "dag.db")
    policy.register("erase", "destructive")

    async def erase(topic, *, context):
        return {"scrubbed": dag.forget(topic, current_run_id=context.run_id)}

    dag = DAGOrchestrator(tmp_path / "dag.db", {"erase": erase}, policy=policy)
    run_id = dag.submit([Step("erase", "erase", {"topic": "sensitive subject"})])
    assert asyncio.run(dag.run(run_id))["status"] == "awaiting_approval"
    dag.approve(run_id, "erase", policy.issue_approval("erase", run_id, "erase"))
    output = asyncio.run(dag.run(run_id))
    assert output["status"] == "succeeded"
    assert output["steps"][0]["args"] == {}
    assert output["steps"][0]["result"] == {"scrubbed": 1}
    dag.close()
    policy.close()
