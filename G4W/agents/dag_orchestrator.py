"""Durable DAG executor with bounded concurrency and per-attempt authorization.

Tools are trusted, cancellation-cooperative async callables. Low-risk tools must
be idempotent: a crash between an effect and its checkpoint can replay a step.
High-risk steps interrupted at that boundary require operator reconciliation.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from .tool_policy import HIGH_RISK, PolicyDenied, ToolLevel, ToolPolicy

_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_FAILED = frozenset({"failed", "cancelled", "blocked"})
_LEASE_SECONDS = 10


@dataclass(frozen=True)
class Step:
    id: str
    tool: str
    args: Mapping[str, Any] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    retries: int = 0
    timeout: float = 30
    approval: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class StepContext:
    run_id: str
    step_id: str
    results: Mapping[str, Any]


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class DAGOrchestrator:
    def __init__(self, path, tools, *, policy=None, max_workers=4):
        if type(max_workers) is not int or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        for name, tool in tools.items():
            if (not isinstance(name, str) or not name.strip() or not callable(tool)
                    or not (inspect.iscoroutinefunction(tool) or inspect.iscoroutinefunction(getattr(tool, "__call__", None)))):
                raise ValueError("Tools must be named async callables")
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.tools = MappingProxyType(dict(tools))
        self._takes_context = {
            name: "context" in inspect.signature(tool).parameters for name, tool in self.tools.items()
        }
        self.policy = policy or ToolPolicy(path)
        self._owns_policy = policy is None
        self.max_workers = max_workers
        self._semaphore = None
        self._loop = None
        self._executions = {}
        self._approvals = {}
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.executescript("""
                PRAGMA foreign_keys = ON;
                PRAGMA secure_delete = ON;
                CREATE TABLE IF NOT EXISTS dag_runs (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, owner TEXT,
                    lease_until REAL, created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dag_steps (
                    run_id TEXT NOT NULL REFERENCES dag_runs(id), id TEXT NOT NULL,
                    tool TEXT NOT NULL, args TEXT NOT NULL, deps TEXT NOT NULL,
                    retries INTEGER NOT NULL, timeout REAL NOT NULL, status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT,
                    effect_level TEXT,
                    PRIMARY KEY (run_id, id)
                );
            """)

    def close(self):
        with self._lock:
            if self._executions:
                raise RuntimeError("Stop active DAG runs before closing the orchestrator")
            self._db.close()
            if self._owns_policy:
                self.policy.close()

    @staticmethod
    def _validate_steps(steps):
        steps = list(steps)
        if not steps:
            raise ValueError("A DAG needs at least one step")
        validated = {}
        for step in steps:
            if not isinstance(step, Step):
                raise ValueError("Expected Step objects")
            ToolPolicy._identifiers(step.id, step.tool)
            if step.id in validated:
                raise ValueError(f"Duplicate step ID: {step.id}")
            if not isinstance(step.depends_on, (tuple, list)):
                raise ValueError("depends_on must be a sequence of step IDs")
            if step.depends_on:
                ToolPolicy._identifiers(*step.depends_on)
            if len(set(step.depends_on)) != len(step.depends_on):
                raise ValueError("Duplicate dependencies are not allowed")
            if type(step.retries) is not int or step.retries < 0:
                raise ValueError("Retries must be a nonnegative integer")
            if (isinstance(step.timeout, bool) or not isinstance(step.timeout, (int, float))
                    or not math.isfinite(step.timeout) or step.timeout <= 0):
                raise ValueError("Timeout must be positive and finite")
            if not isinstance(step.args, Mapping) or any(not isinstance(k, str) for k in step.args):
                raise ValueError("Step args must be a mapping with string keys")
            if "context" in step.args:
                raise ValueError("context is reserved for the executor")
            validated[step.id] = (step, _json(dict(step.args)), _json(step.depends_on))
        remaining = {step.id: set(step.depends_on) for step in steps}
        if any(deps - validated.keys() for deps in remaining.values()):
            raise ValueError("DAG references an unknown dependency")
        self_ids = {step_id for step_id, deps in remaining.items() if step_id in deps}
        if self_ids:
            raise ValueError("DAG contains a cycle")
        while remaining:
            ready = {step_id for step_id, deps in remaining.items() if not deps}
            if not ready:
                raise ValueError("DAG contains a cycle")
            remaining = {step_id: deps - ready for step_id, deps in remaining.items() if step_id not in ready}
        return validated

    def submit(self, steps, run_id=None):
        validated = self._validate_steps(steps)
        missing = [step.tool for step, _, _ in validated.values() if step.tool not in self.tools]
        if missing and any(self.policy.level(name) is None for name in missing):
            raise ValueError(f"Unknown tool adapter: {missing[0]}")
        run_id = uuid.uuid4().hex if run_id is None else run_id
        ToolPolicy._identifiers(run_id)
        with self._lock:
            try:
                with self._db:
                    self._db.execute(
                        "INSERT INTO dag_runs VALUES (?, 'pending', NULL, NULL, ?)", (run_id, time.time()),
                    )
                    self._db.executemany(
                        """INSERT INTO dag_steps
                        (run_id,id,tool,args,deps,retries,timeout,status) VALUES (?,?,?,?,?,?,?,'pending')""",
                        [(run_id, s.id, s.tool, args, deps, s.retries, s.timeout)
                         for s, args, deps in validated.values()],
                    )
            except sqlite3.IntegrityError as error:
                raise ValueError(f"A run with ID {run_id!r} already exists") from error
            self._approvals.update(
                {(run_id, s.id): s.approval for s, _, _ in validated.values() if s.approval is not None}
            )
        return run_id

    def _get_run(self, run_id):
        row = self._db.execute("SELECT * FROM dag_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return row

    def _steps(self, run_id):
        return self._db.execute("SELECT * FROM dag_steps WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()

    def snapshot(self, run_id=None):
        with self._lock:
            if run_id is None:
                runs = self._db.execute("SELECT id FROM dag_runs ORDER BY created_at, id").fetchall()
                return [self.snapshot(row["id"]) for row in runs]
            row = self._get_run(run_id)
            return {
                "id": run_id,
                "status": row["status"],
                "steps": [{
                    "id": step["id"], "tool": step["tool"], "status": step["status"],
                    "depends_on": json.loads(step["deps"]), "attempts": step["attempts"],
                    "args": json.loads(step["args"]),
                    "result": json.loads(step["result"]) if step["result"] is not None else None,
                    "error": step["error"],
                } for step in self._steps(run_id)],
            }

    def approve(self, run_id, step_id, token):
        if ToolPolicy._digest(token) is None:
            raise ValueError("Malformed approval token")
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            run = self._get_run(run_id)
            step = self._db.execute(
                "SELECT * FROM dag_steps WHERE run_id = ? AND id = ?", (run_id, step_id),
            ).fetchone()
            if step is None:
                raise KeyError(step_id)
            if (run["status"] in _TERMINAL or step["status"] not in {"pending", "awaiting_approval"}
                    or self.policy.level(step["tool"]) not in HIGH_RISK):
                raise ValueError("Step is not eligible for approval")
            if run["owner"] is not None and run_id not in self._executions:
                raise ValueError("Approve through the instance that owns the active run")
            self._approvals[(run_id, step_id)] = token
            self._db.execute("UPDATE dag_steps SET status = 'pending', error = NULL WHERE run_id = ? AND id = ?",
                             (run_id, step_id))
            self._db.execute("UPDATE dag_runs SET status = 'pending' WHERE id = ? AND owner IS NULL", (run_id,))

    def cancel(self, run_id):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            run = self._get_run(run_id)
            if run["status"] in _TERMINAL:
                return False
            self._cancel_run(run_id)
            return True

    def _cancel_run(self, run_id):
        self._db.execute(
            "UPDATE dag_runs SET status = 'cancelled', owner = NULL, lease_until = NULL WHERE id = ?", (run_id,),
        )
        self._db.execute(
            """UPDATE dag_steps SET status = 'cancelled', error = 'cancelled'
               WHERE run_id = ? AND status IN ('pending','running','awaiting_approval')""",
            (run_id,),
        )
        for key in list(self._approvals):
            if key[0] == run_id:
                self._approvals.pop(key)
        active = self._executions.get(run_id)
        if active is not None:
            loop, signal = active
            loop.call_soon_threadsafe(signal.set)

    def forget(self, topic, *, current_run_id=None):
        """Clear matching persisted workflow payloads and cancel work that used them."""
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("Topic must be nonempty text")
        topic = topic.strip().casefold()
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            rows = self._db.execute("""
                SELECT s.run_id, s.id, s.args, s.result, r.status AS run_status
                FROM dag_steps s JOIN dag_runs r ON s.run_id = r.id
            """).fetchall()
            affected = set()
            scrubbed = 0
            for row in rows:
                run_id = row["run_id"]
                args = row["args"]
                result = row["result"]
                args_match = self._mentions(json.loads(args), topic)
                result_match = result is not None and self._mentions(json.loads(result), topic)
                if not (args_match or result_match):
                    continue
                self._db.execute(
                    "UPDATE dag_steps SET args = ?, result = ? WHERE run_id = ? AND id = ?",
                    ("{}" if args_match else args, None if result_match else result, run_id, row["id"]),
                )
                scrubbed += 1
                if run_id != current_run_id and row["run_status"] not in _TERMINAL:
                    affected.add(run_id)
            for run_id in affected:
                self._cancel_run(run_id)
            return scrubbed

    @classmethod
    def _mentions(cls, value, topic):
        if isinstance(value, str):
            return topic in value.casefold()
        if isinstance(value, list):
            return any(cls._mentions(item, topic) for item in value)
        if isinstance(value, dict):
            return any(topic in key.casefold() or cls._mentions(item, topic) for key, item in value.items())
        return False

    def recover(self):
        """Return runnable run IDs; live leases and approval pauses are skipped."""
        with self._lock:
            return [row["id"] for row in self._db.execute(
                """SELECT id FROM dag_runs WHERE status IN ('pending','running')
                   AND (owner IS NULL OR lease_until <= ?) ORDER BY created_at, id""", (time.time(),),
            )]

    def _claim(self, run_id, owner):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._get_run(run_id)
            now = time.time()
            if row["status"] not in {"pending", "running"} or (
                row["owner"] is not None and row["lease_until"] > now
            ):
                return False
            self._db.execute(
                "UPDATE dag_runs SET status = 'running', owner = ?, lease_until = ? WHERE id = ?",
                (owner, now + _LEASE_SECONDS, run_id),
            )
            self._db.execute(
                """UPDATE dag_steps SET status = CASE
                       WHEN effect_level IN ('external_notify','destructive','local_write') THEN 'failed'
                       ELSE 'pending' END,
                   error = CASE WHEN effect_level IN ('external_notify','destructive','local_write')
                       THEN 'interrupted_effect_requires_review' ELSE NULL END,
                   attempts = CASE WHEN effect_level IS NULL OR effect_level = 'read_only'
                       THEN max(0, attempts - 1) ELSE attempts END
                   WHERE run_id = ? AND status = 'running'""", (run_id,),
            )
            return True

    def _heartbeat(self, run_id, owner):
        with self._lock, self._db:
            return bool(self._db.execute(
                "UPDATE dag_runs SET lease_until = ? WHERE id = ? AND owner = ?",
                (time.time() + _LEASE_SECONDS, run_id, owner),
            ).rowcount)

    def _owned_step_update(self, run_id, step_id, owner, values, expected=None):
        assignments = ", ".join(f"{name} = ?" for name in values)
        with self._lock, self._db:
            sql = f"""UPDATE dag_steps SET {assignments} WHERE run_id = ? AND id = ?
                AND EXISTS (SELECT 1 FROM dag_runs WHERE id = ? AND owner = ?)"""
            args = (*values.values(), run_id, step_id, run_id, owner)
            if expected is not None:
                sql += " AND status = ?"
                args += (expected,)
            return self._db.execute(sql, args).rowcount == 1

    async def _execute(self, run_id, owner, step, results):
        step_id, tool_name = step["id"], step["tool"]
        assert self._semaphore is not None
        async with self._semaphore:
            level = self.policy.level(tool_name)
            if not self._owned_step_update(
                run_id, step_id, owner, {"status": "running", "effect_level": level}, expected="pending",
            ):
                return
            with self._lock:
                approval = self._approvals.pop((run_id, step_id), None)
            try:
                if tool_name not in self.tools and level is not None:
                    self._owned_step_update(run_id, step_id, owner,
                                            {"status": "failed", "error": "tool_unavailable"})
                    return
                self.policy.authorize(tool_name, run_id, step_id, approval=approval, expected_level=level)
            except PolicyDenied as error:
                status = "awaiting_approval" if error.reason == "approval_required" else "failed"
                self._owned_step_update(run_id, step_id, owner, {"status": status, "error": error.reason})
                return
            attempts = step["attempts"] + 1
            if not self._owned_step_update(run_id, step_id, owner, {"attempts": attempts, "error": None}):
                return
            args = json.loads(step["args"])
            if self._takes_context[tool_name]:
                args["context"] = StepContext(run_id, step_id, MappingProxyType(results))
            try:
                async with asyncio.timeout(step["timeout"]):
                    result = _json(await self.tools[tool_name](**args))
            except TimeoutError:
                error = "timeout"
            except Exception as exc:
                error = type(exc).__name__
            else:
                self._owned_step_update(run_id, step_id, owner,
                                        {"status": "succeeded", "result": result})
                return
            # A timeout on an effecting tool can leave its effect unknown.
            # High risk retries also need a fresh approval for each attempt.
            if attempts <= step["retries"] and (error != "timeout" or level == ToolLevel.READ_ONLY):
                status = "awaiting_approval" if level in HIGH_RISK else "pending"
            else:
                status = "failed"
            self._owned_step_update(run_id, step_id, owner, {"status": status, "error": error})

    def _finalize(self, run_id, owner, status):
        with self._lock, self._db:
            self._db.execute(
                "UPDATE dag_runs SET status = ?, owner = NULL, lease_until = NULL WHERE id = ? AND owner = ?",
                (status, run_id, owner),
            )
            if status in _TERMINAL:
                for key in list(self._approvals):
                    if key[0] == run_id:
                        self._approvals.pop(key)

    async def run(self, run_id):
        loop = asyncio.get_running_loop()
        owner = uuid.uuid4().hex
        with self._lock:
            if self._loop is not loop:
                if self._executions:
                    raise RuntimeError("Active runs must use the same event loop")
                self._loop = loop
                self._semaphore = asyncio.Semaphore(self.max_workers)
            if not self._claim(run_id, owner):
                return self.snapshot(run_id)
            signal = asyncio.Event()
            self._executions[run_id] = loop, signal

        active = {}
        cancelled = asyncio.create_task(signal.wait())
        try:
            while self._heartbeat(run_id, owner) and not signal.is_set():
                with self._lock:
                    rows = {s["id"]: s for s in self._steps(run_id)}
                changed = False
                for step_id, step in rows.items():
                    if step["status"] not in {"pending", "awaiting_approval"} or step_id in active:
                        continue
                    deps = json.loads(step["deps"])
                    if any(rows[dep]["status"] in _FAILED for dep in deps):
                        self._owned_step_update(run_id, step_id, owner,
                                                {"status": "blocked", "error": "dependency_failed"})
                        changed = True
                    elif step["status"] == "pending" and all(rows[dep]["status"] == "succeeded" for dep in deps):
                        results = {dep: json.loads(rows[dep]["result"]) for dep in deps}
                        active[step_id] = asyncio.create_task(self._execute(run_id, owner, step, results))
                if active:
                    done, _ = await asyncio.wait(
                        (cancelled, *active.values()), timeout=1, return_when=asyncio.FIRST_COMPLETED,
                    )
                    for step_id, task in list(active.items()):
                        if task in done:
                            task.result()
                            active.pop(step_id)
                elif not changed:
                    states = {step["status"] for step in rows.values()}
                    status = ("awaiting_approval" if "awaiting_approval" in states else
                              "failed" if states & _FAILED else "succeeded")
                    self._finalize(run_id, owner, status)
                    break
        except BaseException:
            # Release only after child tasks have stopped, so a retried run
            # cannot take the same step while its predecessor is executing.
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(), return_exceptions=True)
            self._finalize(run_id, owner, "pending")
            raise
        finally:
            for task in (*active.values(), cancelled):
                task.cancel()
            await asyncio.gather(cancelled, *active.values(), return_exceptions=True)
            with self._lock:
                self._executions.pop(run_id, None)
        return self.snapshot(run_id)
