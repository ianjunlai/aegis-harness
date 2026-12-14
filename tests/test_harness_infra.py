from __future__ import annotations

from pathlib import Path

from backend.router.models import ToolUseBlock
from core.harness import (
    HookManager,
    MemoryManager,
    PermissionGuard,
    SandboxExecutor,
    SkillLoader,
    ToolRegistry,
)


def test_hook_manager_short_circuits_on_first_non_none() -> None:
    """Verify HookManager stops invoking later hooks once a hook returns a value."""
    hooks = HookManager()
    called: list[str] = []

    def first_hook(_block):
        called.append("first")
        return "blocked"

    def second_hook(_block):
        called.append("second")
        return None

    hooks.register("PreToolUse", first_hook)
    hooks.register("PreToolUse", second_hook)

    result = hooks.trigger("PreToolUse", {"name": "bash"})
    assert result == "blocked"
    assert called == ["first"]


def test_permission_guard_blocks_deny_list_escape_and_plan_mode(tmp_path: Path) -> None:
    """Verify deny list, workspace boundary, confirmation callback, and Plan Mode."""
    approvals: list[str] = []

    def fake_approve(name: str, _args: dict, _reason: str) -> bool:
        approvals.append(name)
        return True

    guard = PermissionGuard(
        tmp_path,
        plan_mode=True,
        approval_callback=fake_approve,
    )

    write_blk = ToolUseBlock(
        id="t1", name="write_file", input={"path": "a.txt", "content": "hi"}
    )
    assert "Plan Mode is active" in (guard.check(write_blk) or "")

    guard.approve_plan()
    assert guard.check(write_blk) is None

    escape_blk = ToolUseBlock(
        id="t2", name="read_file", input={"path": "../secret.txt"}
    )
    assert "outside the workspace" in (guard.check(escape_blk) or "")

    denied_bash = ToolUseBlock(
        id="t3", name="bash", input={"command": "sudo rm -rf /"}
    )
    assert "deny list" in (guard.check(denied_bash) or "")

    confirm_bash = ToolUseBlock(
        id="t4", name="bash", input={"command": "rm temp.log"}
    )
    assert guard.check(confirm_bash) is None
    assert approvals == ["bash"]


def test_sandbox_executor_and_tool_registry_crud(tmp_path: Path) -> None:
    """Verify builtin write/read/edit/glob/bash tools operate safely inside tmp_path."""
    executor = SandboxExecutor(tmp_path)
    registry = ToolRegistry()
    registry.register_builtin_tools(executor)

    assert "Wrote" in registry.dispatch(
        "write_file", {"path": "src/demo.py", "content": "x = 1\n"}
    )
    assert registry.dispatch("read_file", {"path": "src/demo.py"}) == "x = 1"
    assert "Edited" in registry.dispatch(
        "edit_file", {"path": "src/demo.py", "old_text": "x = 1", "new_text": "x = 2"}
    )
    assert registry.dispatch("read_file", {"path": "src/demo.py"}) == "x = 2"
    assert "demo.py" in registry.dispatch("glob", {"pattern": "**/*.py"})

    bash_out = registry.dispatch("bash", {"command": "echo hello_aegis"})
    assert "exit_code=0" in bash_out
    assert "hello_aegis" in bash_out


def test_skill_loader_parses_frontmatter_and_loads_content(tmp_path: Path) -> None:
    """Verify SkillLoader scans SKILL.md manifests and parses YAML frontmatter."""
    skill_dir = tmp_path / "tdd-fix"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: tdd-fix\ndescription: Test-driven bug fix\ndefault_goal: pytest=0\n---\n# Steps\nRun pytest.\n",
        encoding="utf-8",
    )

    loader = SkillLoader(skills_dir=tmp_path)
    assert "tdd-fix: Test-driven bug fix" in loader.list_skills()
    assert "Run pytest." in loader.load_skill("tdd-fix")
    meta = loader.get_skill("tdd-fix")
    assert meta is not None and meta["default_goal"] == "pytest=0"


def test_memory_manager_persists_and_searches_records(tmp_path: Path) -> None:
    """Verify MemoryManager writes records.jsonl, updates MEMORY.md, and searches keywords."""
    memory = MemoryManager(tmp_path)
    msg = memory.save_memory(
        "Test Command",
        "Always run pytest -v from project root.",
        category="workflow",
    )
    assert "Saved memory" in msg
    assert "Test Command" in memory.read_index()
    assert "pytest -v" in memory.search_memory("pytest")