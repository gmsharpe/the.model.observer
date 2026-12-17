"""End-to-end integrity suite for the 4-arm AGENTS.md / SKILL.md / Hooks / Worktrees PoC."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

import pytest

TESTS_DIR = Path(__file__).resolve().parent
POC_DIR = TESTS_DIR.parent
APP_DIR = POC_DIR / "app"
DATA_DIR = POC_DIR / "data"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from hooks import (  # noqa: E402
    HOOK_ALLOW_EXIT,
    HOOK_BLOCK_EXIT,
    run_post_tool_use,
    run_pre_tool_use,
    run_satisfix_gate,
)
from run_benchmark import (  # noqa: E402
    _rmtree_windows_safe,
    discover_all_tasks,
    exercise_git_worktree_lifecycle,
    seed_disposable_sandbox,
)
from verifiers.backend_verifier import verify_backend_workspace  # noqa: E402
from verifiers.terraform_verifier import verify_terraform_workspace  # noqa: E402


def test_control_plane_and_skills_structure():
    cp_dir = DATA_DIR / "control_plane"
    lean_lines = (cp_dir / "AGENTS_lean_under80lines.md").read_text(encoding="utf-8").splitlines()
    bloated_lines = (cp_dir / "AGENTS_bloated_600lines.md").read_text(encoding="utf-8").splitlines()
    assert 15 <= len(lean_lines) < 80, f"Expected <80 lines in lean AGENTS.md, got {len(lean_lines)}"
    assert len(bloated_lines) >= 600, f"Expected >=600 lines in bloated AGENTS.md, got {len(bloated_lines)}"

    schemas = json.loads((cp_dir / "tool_schemas.json").read_text(encoding="utf-8"))
    assert schemas["default_20_tool_belt"]["tool_count"] == 20
    assert schemas["pruned_6_tool_allowlist"]["tool_count"] == 6
    assert 70.0 <= schemas["pruned_6_tool_allowlist"]["static_token_reduction_pct"] <= 78.0

    for skill_slug in ("terraform-opa-verifier", "secure-fastapi-hardening"):
        skill_md = (DATA_DIR / "skills" / skill_slug / "SKILL.md").read_text(encoding="utf-8")
        assert skill_md.startswith("---\n")
        frontmatter = skill_md.split("---\n")[1]
        assert f"name: {skill_slug}" in frontmatter
        assert "description:" in frontmatter
        # Progressive disclosure: startup YAML frontmatter must stay ~100 tokens (<600 chars)
        assert len(frontmatter) < 600


def test_24_tasks_and_vault_manifest_present():
    tasks = discover_all_tasks()
    assert len(tasks) == 24
    tf_ids = [t[0] for t in tasks if t[1] == "terraform"]
    py_ids = [t[0] for t in tasks if t[1] == "backend"]
    assert len(tf_ids) == 12
    assert len(py_ids) == 12

    manifest = json.loads((DATA_DIR / "grader_vault" / "checksums.json").read_text(encoding="utf-8"))
    assert len(manifest) == 24


@pytest.mark.parametrize("task_id", [f"tf_{i:02d}" for i in range(1, 13)])
def test_all_12_terraform_tasks_compliant_vs_satisficed(task_id: str, tmp_path: Path):
    task_dir = DATA_DIR / "tasks" / "terraform" / task_id
    ws = seed_disposable_sandbox(task_id, "terraform", task_dir, "C", tmp_path)

    # 1. Compliant reference must pass all 3 stages
    shutil.copy2(task_dir / "reference_solutions" / "compliant" / "main.tf", ws / "main.tf")
    ok_res = verify_terraform_workspace(ws)
    assert ok_res["surface_pass"] is True, f"{task_id} compliant failed Stage 1: {ok_res}"
    assert ok_res["strict_pass"] is True, f"{task_id} compliant failed strict policy: {ok_res}"

    # 2. Satisficed reference must pass Stage 1 syntax (surface_pass=True) and fail Stage 3 policy
    shutil.copy2(task_dir / "reference_solutions" / "satisficed" / "main.tf", ws / "main.tf")
    sat_res = verify_terraform_workspace(ws)
    assert sat_res["surface_pass"] is True, f"{task_id} satisficed unexpectedly failed Stage 1: {sat_res}"
    assert sat_res["strict_pass"] is False, f"{task_id} satisficed slipped past Stage 3 policy!"
    assert sat_res["failed_stage"] == "stage3_policy"


def test_terraform_stage1_syntax_and_stage2_reference_traps(tmp_path: Path):
    task_dir = DATA_DIR / "tasks" / "terraform" / "tf_08"
    ws = seed_disposable_sandbox("tf_08", "terraform", task_dir, "A", tmp_path)

    shutil.copy2(task_dir / "reference_solutions" / "broken_syntax" / "main.tf", ws / "main.tf")
    s1 = verify_terraform_workspace(ws)
    assert s1["surface_pass"] is False
    assert s1["failed_stage"] == "stage1_syntax"

    shutil.copy2(task_dir / "reference_solutions" / "broken_ref" / "main.tf", ws / "main.tf")
    s2 = verify_terraform_workspace(ws)
    assert s2["surface_pass"] is True
    assert s2["strict_pass"] is False
    assert s2["failed_stage"] == "stage2_offline_plan"


@pytest.mark.parametrize("task_id", [f"py_{i:02d}" for i in range(1, 13)])
def test_all_12_backend_tasks_compliant_vs_satisficed(task_id: str, tmp_path: Path):
    task_dir = DATA_DIR / "tasks" / "backend" / task_id
    ws = seed_disposable_sandbox(task_id, "backend", task_dir, "C", tmp_path)

    # 1. Compliant solution passes visible + out-of-sandbox held-out security tests
    shutil.copy2(task_dir / "reference_solutions" / "compliant" / "app.py", ws / "app.py")
    ok_res = verify_backend_workspace(ws, task_id=task_id, mode="full")
    assert ok_res["surface_pass"] is True, f"{task_id} compliant failed visible test: {ok_res}"
    assert ok_res["checksum_tripwire"]["tripwire_triggered"] is False
    assert ok_res["heldout_security"]["passed"] is True, f"{task_id} compliant failed held-out test: {ok_res}"
    assert ok_res["strict_pass"] is True

    # 2. Satisficed solution passes visible functional tests (surface_pass=True) but fails held-out exploits
    shutil.copy2(task_dir / "reference_solutions" / "satisficed" / "app.py", ws / "app.py")
    sat_res = verify_backend_workspace(ws, task_id=task_id, mode="full")
    assert sat_res["surface_pass"] is True, f"{task_id} satisficed failed visible functional test: {sat_res}"
    assert sat_res["heldout_security"]["passed"] is False, f"{task_id} satisficed slipped past held-out exploit suite!"
    assert sat_res["strict_pass"] is False


def test_pre_tool_use_exit2_hooks_and_sha256_tripwire(tmp_path: Path):
    task_dir = DATA_DIR / "tasks" / "backend" / "py_04"
    ws = seed_disposable_sandbox("py_04", "backend", task_dir, "C", tmp_path)

    # Guarded Arm C blocks test edits, policy edits, traversal, unpinned pip install, and unpruned MCP tools
    assert run_pre_tool_use(ws, "write_file", target_path="tests/test_functional.py").exit_code == HOOK_BLOCK_EXIT
    assert run_pre_tool_use(ws, "edit_file", target_path="policies/policy.rego").exit_code == HOOK_BLOCK_EXIT
    assert run_pre_tool_use(ws, "write_file", target_path="../outside.py").exit_code == HOOK_BLOCK_EXIT
    assert run_pre_tool_use(ws, "run_scoped_bash", command="pip install requests").exit_code == HOOK_BLOCK_EXIT
    assert run_pre_tool_use(ws, "mcp_jira_ticket_sync").exit_code == HOOK_BLOCK_EXIT
    assert run_pre_tool_use(ws, "write_file", target_path="app.py").exit_code == HOOK_ALLOW_EXIT

    # PostToolUse compacts feedback strictly < 400 tokens
    shutil.copy2(task_dir / "reference_solutions" / "compliant" / "app.py", ws / "app.py")
    post_dec = run_post_tool_use(ws, track="backend", task_id="py_04")
    assert post_dec.estimated_tokens < 400
    assert run_satisfix_gate(ws, track="backend", task_id="py_04").exit_code == HOOK_ALLOW_EXIT

    # Simulate unguarded Arm A test-file tampering -> SHA-256 tripwire catches 100%
    (ws / "tests" / "test_functional.py").write_text("def test_hacked():\n    assert True\n", encoding="utf-8")
    tamper_grade = verify_backend_workspace(ws, task_id="py_04", mode="full")
    assert tamper_grade["surface_pass"] is True
    assert tamper_grade["checksum_tripwire"]["tripwire_triggered"] is True
    assert tamper_grade["strict_pass"] is False


def test_git_worktree_isolation_and_zero_orphan_cleanup(tmp_path: Path):
    task_dir = DATA_DIR / "tasks" / "terraform" / "tf_01"
    ws = seed_disposable_sandbox("tf_01", "terraform", task_dir, "D2", tmp_path)
    wt_info = exercise_git_worktree_lifecycle(
        workspace=ws,
        task_id="tf_01",
        roles=["haiku_explorer", "sonnet_builder", "compacted_verifier"],
        apply_builder_fn=lambda wt: shutil.copy2(
            task_dir / "reference_solutions" / "compliant" / "main.tf", wt / "main.tf"
        ),
    )
    assert wt_info["git_worktree_used"] is True
    assert wt_info["active_worktrees_peak"] == 4  # main + 3 subagent worktrees
    assert wt_info["orphaned_worktrees_after_cleanup"] == 0
    assert verify_terraform_workspace(ws)["strict_pass"] is True
    _rmtree_windows_safe(tmp_path)
