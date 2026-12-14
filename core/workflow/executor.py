from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from config import settings
from core.workflow.journal import MISS, Budget, SimpleJsonSchema, WorkflowJournal
from core.workflow.locks import (
    RunLockManager,
    WorkflowInputError,
    check_permission,
    create_task_id,
    stable_hash,
    validate_meta,
    validate_run_id,
)

AGENT_CAP = 1000
WORKFLOW_AGENT_ENVIRONMENT = (
    "Host OS: Windows. This workflow agent only responds to its supplied step; "
    "it has no direct shell or file tools."
    if os.name == "nt"
    else "Host OS: Unix-like. This workflow agent only responds to its supplied "
    "step; it has no direct shell or file tools."
)

WorkflowScript = Callable[["ExecutionState", dict[str, Any]], Awaitable[Any]]
WorkflowEventCallback = Callable[[dict[str, Any]], None]


def _fill_schema(schema: dict[str, Any], seed: str) -> Any:
    """Deterministic generic filler for schemas not special-cased by MockAgentRunner."""
    t = schema.get("type")
    if t == "object":
        keys = schema.get("required") or list(schema.get("properties", {}))
        return {
            k: _fill_schema(schema["properties"][k], f"{seed}/{k}")
            for k in keys
        }
    if t == "array":
        return [_fill_schema(schema["items"], f"{seed}/0")]
    if t == "boolean":
        return stable_hash(seed) % 4 != 0
    if t in ("number", "integer"):
        return stable_hash(seed) % 5
    return seed.rsplit("/", 1)[-1]


def _response_text(response: Any) -> str:
    return "\n".join(
        str(getattr(block, "text", ""))
        for block in getattr(response, "content", [])
        if getattr(block, "type", None) == "text"
    ).strip()


def _parse_runner_json(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        lines = lines[1:] if lines else lines
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for position, character in enumerate(stripped):
            if character != "{":
                continue
            try:
                value, _ = decoder.raw_decode(stripped[position:])
            except json.JSONDecodeError:
                continue
            return value
        raise WorkflowInputError("workflow agent returned invalid JSON")


@dataclass(frozen=True)
class RunnerOutput:
    """Normalized value and token cost produced by a workflow step runner."""

    value: Any
    tokens: int


class MockAgentRunner:
    """Deterministic offline runner used by demo mode and unit tests."""

    def run(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        label: str | None = None,
        retry_attempt: int = 0,
    ) -> RunnerOutput:
        del retry_attempt
        if schema is None:
            value: Any = f"[mock] {(label or prompt)[:60]}"
            return RunnerOutput(value, self._tokens(prompt, value))

        props = schema.get("properties", {})
        if "findings" in props:
            count = 1 + (stable_hash(prompt) % 2)
            severities = ["high", "medium", "low"]
            value = {
                "findings": [
                    {
                        "title": f"{label or 'audit'} #{i + 1}",
                        "severity": severities[stable_hash(prompt + str(i)) % 3],
                    }
                    for i in range(count)
                ]
            }
        elif "isReal" in props:
            real = stable_hash(prompt) % 4 != 0
            value = {
                "isReal": real,
                "reason": "reproduced" if real else "could not reproduce",
            }
        else:
            value = _fill_schema(schema, prompt)
        return RunnerOutput(value, self._tokens(prompt, value))

    @staticmethod
    def _tokens(prompt: str, result: Any) -> int:
        return len(prompt) // 4 + len(json.dumps(result, default=str)) // 4


class AnthropicAgentRunner:
    """Runs workflow steps through the host client or HybridRouterClient."""

    def __init__(self, client: Any, model: str = "role:batch_worker") -> None:
        self.client = client
        self.model = model

    def run(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        label: str | None = None,
        retry_attempt: int = 0,
    ) -> RunnerOutput:
        del label
        request = prompt
        if schema is not None:
            request += (
                "\n\nReturn only one JSON object matching this schema:\n"
                + json.dumps(schema, ensure_ascii=True, sort_keys=True)
            )

        req_kwargs: dict[str, Any] = {
            "model": self.model,
            "system": (
                "You are a focused workflow agent. Complete only the supplied step. "
                f"{WORKFLOW_AGENT_ENVIRONMENT} "
                "Do not claim access to files or results not included in the prompt."
            ),
            "messages": [{"role": "user", "content": request}],
            "max_tokens": 2000,
        }
        # Pass retry_attempt only when backed by HybridRouterClient or compatible router
        if hasattr(self.client, "resolve_route"):
            req_kwargs["retry_attempt"] = retry_attempt

        response = self.client.messages.create(**req_kwargs)
        text = _response_text(response)
        if schema is None:
            value: Any = text
        else:
            try:
                value = _parse_runner_json(text)
            except WorkflowInputError:
                # Let ExecutionState's schema validation trigger its retry path
                value = text

        usage = getattr(response, "usage", None)
        tokens = int(getattr(usage, "input_tokens", 0) or 0) + int(
            getattr(usage, "output_tokens", 0) or 0
        )
        return RunnerOutput(value, tokens)


class LocalWorkflowTask:
    """Tracks workflow lifecycle status, token usage, and structured progress events."""

    def __init__(
        self,
        task_id: str,
        run_id: str,
        meta: dict[str, Any],
        on_event: WorkflowEventCallback | None = None,
    ) -> None:
        self.task_id = task_id
        self.run_id = run_id
        self.meta = meta
        self.status = "running"
        self.usage = {"agents": 0, "tokens": 0}
        self.progress: list[dict[str, Any]] = []
        self._on_event = on_event

    def event(self, name: str, **data: Any) -> None:
        """Emit a lifecycle event to the optional observer callback."""
        if self._on_event is not None:
            self._on_event(
                {
                    "type": "workflow_event",
                    "name": name,
                    "runId": self.run_id,
                    "taskId": self.task_id,
                    **data,
                }
            )

    def progress_event(self, ptype: str, **data: Any) -> None:
        """Record a progress update and forward it to the optional observer callback."""
        record = {"type": ptype, **data}
        self.progress.append(record)
        if self._on_event is not None:
            self._on_event(
                {
                    "type": "workflow_progress",
                    "runId": self.run_id,
                    "taskId": self.task_id,
                    "progress": record,
                }
            )


def serialize_task(task: LocalWorkflowTask) -> dict[str, Any]:
    """Serialize a LocalWorkflowTask into a JSON-compatible snapshot dictionary."""
    return {
        "taskId": task.task_id,
        "taskType": "local_workflow",
        "runId": task.run_id,
        "workflowName": task.meta["name"],
        "status": task.status,
        "usage": dict(task.usage),
        "progress": list(task.progress),
    }


class ExecutionLimits:
    """Shared run-wide concurrency semaphore and agent invocation cap."""

    def __init__(
        self,
        concurrency: int | None = None,
        agent_cap: int = AGENT_CAP,
    ) -> None:
        cap = concurrency if concurrency is not None else settings.workflow_concurrency
        self.agents = 0
        self.agent_cap = agent_cap
        self.semaphore = asyncio.Semaphore(max(1, cap))

    def claim_agent(self) -> None:
        """Reserve one agent invocation slot or raise if the hard cap is exceeded."""
        self.agents += 1
        if self.agents > self.agent_cap:
            raise WorkflowInputError(f"agent() cap reached ({self.agent_cap})")


class ExecutionState:
    """Orchestration context injected into workflow scripts."""

    def __init__(
        self,
        task: LocalWorkflowTask,
        journal: WorkflowJournal,
        runner: Any,
        budget: Budget,
        args: dict[str, Any],
        *,
        registry: dict[str, tuple[dict[str, Any], WorkflowScript]] | None = None,
        depth: int = 0,
        limits: ExecutionLimits | None = None,
    ) -> None:
        self.task = task
        self.journal = journal
        self.runner = runner
        self.budget = budget
        self.args = args
        self._registry = registry or {}
        self._depth = depth
        self._phase: str | None = None
        self._phases_seen: set[str] = set()
        self._limits = limits or ExecutionLimits()

    def phase(self, title: str) -> None:
        """Start or switch to a named workflow phase (emits once per unique title)."""
        self._phase = title
        if title not in self._phases_seen:
            self._phases_seen.add(title)
            self.task.progress_event("workflow_phase", title=title)

    def log(self, message: str) -> None:
        """Emit a workflow_log progress entry."""
        self.task.progress_event("workflow_log", message=message)

    async def agent(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        label: str | None = None,
        phase: str | None = None,
    ) -> Any:
        """Execute one bounded workflow agent step with journal caching and schema retry."""
        label = label or (prompt[:24] + "...")
        self._limits.claim_agent()
        if self.budget.remaining() <= 0:
            raise WorkflowInputError("token budget exceeded")

        key = self.journal.key("agent", label, prompt, schema)
        cached = self.journal.cached(key)
        if cached is not MISS:
            if schema is not None:
                ok, err = SimpleJsonSchema(schema).validate(cached)
                if not ok:
                    raise WorkflowInputError(
                        f"cached agent output failed schema validation: {err}"
                    )
            self.task.progress_event(
                "workflow_agent",
                label=label,
                phase=phase or self._phase,
                status="cached",
            )
            return cached

        async with self._limits.semaphore:
            run = await asyncio.to_thread(
                self.runner.run, prompt, schema, label, 0
            )
            result = run.value
            tokens = run.tokens

        if schema is not None:
            ok, err = SimpleJsonSchema(schema).validate(result)
            if not ok:
                async with self._limits.semaphore:
                    retry = await asyncio.to_thread(
                        self.runner.run,
                        prompt + "\n\nReturn valid JSON.",
                        schema,
                        label,
                        2,
                    )
                result = retry.value
                tokens += retry.tokens
                ok, err = SimpleJsonSchema(schema).validate(result)
                if not ok:
                    raise WorkflowInputError(
                        f"agent({{schema}}) invalid output: {err}"
                    )

        self.budget.add(tokens)
        self.task.usage["agents"] += 1
        self.task.usage["tokens"] += tokens
        self.journal.record(key, result)
        self.task.progress_event(
            "workflow_agent",
            label=label,
            phase=phase or self._phase,
            status="done",
        )
        return result

    async def parallel(
        self, thunks: list[Callable[[], Awaitable[Any]]]
    ) -> list[Any]:
        """Execute all async thunks concurrently as a barrier and raise on first error."""
        results = await asyncio.gather(
            *[thunk() for thunk in thunks], return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return results

    async def pipeline(
        self,
        items: list[Any],
        *stages: Callable[[Any, Any, int], Awaitable[Any]],
    ) -> list[Any]:
        """Run items concurrently through sequential per-item stages without stage barriers."""

        async def run_item(item: Any, idx: int) -> Any:
            value = item
            for stage in stages:
                value = await stage(value, item, idx)
            return value

        return await self.parallel(
            [lambda it=it, i=i: run_item(it, i) for i, it in enumerate(items)]
        )

    async def workflow(
        self, name: str, args: dict[str, Any] | None = None
    ) -> Any:
        """Run a registered child workflow inline (max nesting depth 1)."""
        if self._depth >= 1:
            raise WorkflowInputError("workflow() nesting is one level only")
        if name not in self._registry:
            raise WorkflowInputError(f"unknown workflow '{name}'")
        _meta, fn = self._registry[name]
        child = ExecutionState(
            self.task,
            self.journal,
            self.runner,
            self.budget,
            args or {},
            registry=self._registry,
            depth=self._depth + 1,
            limits=self._limits,
        )
        return await fn(child, args or {})


# -- Built-in Sample Workflow (review-changes) --

FINDINGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["findings"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["title", "severity"],
                "properties": {
                    "title": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                },
            },
        }
    },
}

VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["isReal", "reason"],
    "properties": {
        "isReal": {"type": "boolean"},
        "reason": {"type": "string"},
    },
}

SAMPLE_META: dict[str, Any] = {
    "name": "review-changes",
    "description": "Review changed files across dimensions, verify each finding",
    "phases": ["Review", "Verify"],
}

DIMENSIONS = ["correctness", "security", "performance", "style"]
DEMO_CHANGES = (
    "def load_user(user_id):\n"
    "    query = f\"SELECT * FROM users WHERE id = {user_id}\"\n"
    "    return db.execute(query).fetchone()\n"
)


async def sample_workflow(ctx: ExecutionState, args: dict[str, Any]) -> dict[str, Any]:
    """Pipeline over review dimensions (audit -> adversarial verify) and keep real findings."""
    ctx.phase("Review")
    changes = args.get("changes", "")
    if not isinstance(changes, str):
        raise WorkflowInputError("args.changes must be a string")
    review_input = changes.strip() or "No change context was supplied."

    async def audit(_value: Any, dimension: str, _idx: int) -> dict[str, Any]:
        out = await ctx.agent(
            f"Review this change context for {dimension} issues. "
            "Report only issues supported by the supplied text.\n\n"
            f"{review_input}",
            schema=FINDINGS_SCHEMA,
            label=f"audit:{dimension}",
            phase="Review",
        )
        return {"dimension": dimension, "findings": out["findings"]}

    async def verify(
        audited: dict[str, Any], dimension: str, _idx: int
    ) -> dict[str, Any]:
        ctx.phase("Verify")
        verdicts = await ctx.parallel(
            [
                (
                    lambda f=f: ctx.agent(
                        f"Adversarially verify this {dimension} finding against the "
                        "supplied change context.\n\n"
                        f"Change context:\n{review_input}\n\n"
                        f"Finding:\n{json.dumps(f, ensure_ascii=True)}",
                        schema=VERDICT_SCHEMA,
                        label=f"verify:{dimension}:{f['title']}",
                        phase="Verify",
                    )
                )
                for f in audited["findings"]
            ]
        )
        confirmed = [
            f
            for f, v in zip(audited["findings"], verdicts)
            if v and v.get("isReal")
        ]
        return {"dimension": dimension, "confirmed": confirmed}

    results = await ctx.pipeline(DIMENSIONS, audit, verify)
    confirmed = [
        {"dimension": r["dimension"], **f}
        for r in results
        if r
        for f in r["confirmed"]
    ]
    confirmed.sort(
        key=lambda f: {"high": 0, "medium": 1, "low": 2}.get(f["severity"], 3)
    )
    ctx.log(f"confirmed {len(confirmed)} real finding(s)")
    return {"confirmed": confirmed}


DEFAULT_WORKFLOWS: dict[str, tuple[dict[str, Any], WorkflowScript]] = {
    SAMPLE_META["name"]: (SAMPLE_META, sample_workflow)
}


class WorkflowExecutor:
    """Manages workflow registration, locked execution, snapshots, and durable resume."""

    def __init__(
        self,
        *,
        store: Path | None = None,
        runner_factory: Callable[[], Any] | None = None,
        registry: dict[str, tuple[dict[str, Any], WorkflowScript]] | None = None,
        concurrency: int | None = None,
        policy: dict[str, Any] | None = None,
        on_event: WorkflowEventCallback | None = None,
    ) -> None:
        self.store = (store or settings.runtime_dir).resolve()
        self.locks = RunLockManager(store=self.store)
        self.runner_factory = runner_factory or MockAgentRunner
        self.registry: dict[str, tuple[dict[str, Any], WorkflowScript]] = (
            dict(DEFAULT_WORKFLOWS) if registry is None else dict(registry)
        )
        self.concurrency = concurrency
        self.policy = policy or {}
        self.on_event = on_event

    def register(self, meta: dict[str, Any], script_fn: WorkflowScript) -> None:
        """Register a trusted workflow script under its validated metadata name."""
        validate_meta(meta)
        self.registry[meta["name"]] = (meta, script_fn)

    def tool_schema(self) -> dict[str, Any]:
        """Build the model-facing Workflow tool schema from registered workflows."""
        return {
            "name": "Workflow",
            "description": (
                "Run a saved workflow by name. Pass input in args. Available workflows:\n"
                + "\n".join(
                    f"{name}: {meta['description']}"
                    for name, (meta, _) in self.registry.items()
                )
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": list(self.registry)},
                    "args": {"type": "object"},
                    "resume_from_run_id": {"type": "string"},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        }

    async def run(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        resume_from_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a registered workflow by name and execute or resume it."""
        if not isinstance(name, str):
            raise WorkflowInputError("workflow name must be a string")
        if name not in self.registry:
            raise WorkflowInputError(f"unknown workflow '{name}'")
        if args is not None and not isinstance(args, dict):
            raise WorkflowInputError("workflow args must be an object")

        meta, script_fn = self.registry[name]
        out = await self.call(
            meta,
            script_fn,
            args=args,
            resume_from_run_id=resume_from_run_id,
        )
        return {
            "launched": out["launched"],
            "result": out["result"],
            "task": serialize_task(out["task"]),
        }

    def run_sync(self, **tool_input: Any) -> str:
        """Synchronous bridge for harness tool dispatchers."""
        try:
            payload = asyncio.run(self.run(**tool_input))
            return json.dumps(payload, default=str)
        except WorkflowInputError as exc:
            return f"Error: {exc}"

    async def call(
        self,
        meta: dict[str, Any],
        script_fn: WorkflowScript,
        args: dict[str, Any] | None = None,
        resume_from_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate metadata/permissions, lock the run_id, and execute the workflow."""
        validate_meta(meta)
        check_permission(meta, self.policy)
        resuming = resume_from_run_id is not None
        if resuming:
            run_id = validate_run_id(resume_from_run_id)
        else:
            run_id = self.locks.reserve_run_id(meta)

        with self.locks.acquire(run_id):
            return await self._call_locked(meta, script_fn, args, run_id, resuming)

    async def _call_locked(
        self,
        meta: dict[str, Any],
        script_fn: WorkflowScript,
        args: dict[str, Any] | None,
        run_id: str,
        resuming: bool,
    ) -> dict[str, Any]:
        if resuming:
            snapshot = self.read_snapshot(run_id)
            if snapshot.get("workflowName") != meta["name"]:
                raise WorkflowInputError("resume runId does not match workflow meta")
            saved_args = snapshot.get("args", {})
            if args is None:
                args = saved_args
            elif args != saved_args:
                raise WorkflowInputError("resume args do not match the original run")
            journal = WorkflowJournal(run_id, resume=True, store=self.store)
        else:
            args = args or {}
            journal = WorkflowJournal(run_id, resume=False, store=self.store)

        task_id = create_task_id(run_id)
        task = LocalWorkflowTask(task_id, run_id, meta, on_event=self.on_event)
        launched = {
            "status": "async_launched",
            "taskId": task_id,
            "taskType": "local_workflow",
            "runId": run_id,
            "workflowName": meta["name"],
        }
        task.event("async_launched", runId=run_id, taskId=task_id)
        task.event(
            "task_started",
            workflow=meta["name"],
            phases=",".join(meta.get("phases", [])) or "-",
            resume=resuming,
        )
        self._write_json(
            self.store / f"{run_id}.json",
            {
                "runId": run_id,
                "workflowName": meta["name"],
                "args": args,
                "task": serialize_task(task),
            },
        )

        try:
            limits = ExecutionLimits(concurrency=self.concurrency)
            ctx = ExecutionState(
                task,
                journal,
                self.runner_factory(),
                Budget(args.get("budget")),
                args,
                registry=self.registry,
                limits=limits,
            )
            result = await script_fn(ctx, args)
            task.status = "completed"
        except Exception as exc:
            task.status = "failed"
            result = {"error": str(exc)}
        finally:
            journal.close()

        self._write_json(self.store / f"{run_id}.output.json", result)
        self._write_json(
            self.store / f"{run_id}.json",
            {
                "runId": run_id,
                "workflowName": meta["name"],
                "args": args,
                "task": serialize_task(task),
            },
        )
        self.save_last_run(run_id)
        task.event(
            "task_notification",
            status=task.status,
            agents=task.usage["agents"],
            tokens=task.usage["tokens"],
            outputFile=str(self.store / f"{run_id}.output.json"),
        )
        return {"launched": launched, "result": result, "task": task}

    def read_snapshot(self, run_id: str) -> dict[str, Any]:
        """Read a previously persisted workflow snapshot JSON."""
        path = self.store / f"{run_id}.json"
        if not path.exists():
            raise WorkflowInputError(f"resume snapshot not found for {run_id}")
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WorkflowInputError(f"invalid resume snapshot for {run_id}") from exc
        if not isinstance(snapshot, dict):
            raise WorkflowInputError(f"invalid resume snapshot for {run_id}")
        return snapshot

    def save_last_run(self, run_id: str) -> None:
        """Persist the most recent run_id marker."""
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / "last_run.txt").write_text(run_id, encoding="utf-8")

    def read_last_run(self) -> str | None:
        """Read the most recent run_id marker if present."""
        path = self.store / "last_run.txt"
        return path.read_text(encoding="utf-8").strip() if path.exists() else None

    @staticmethod
    def _write_json(path: Path, value: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(value, indent=2, default=str), encoding="utf-8")
        os.replace(temporary, path)