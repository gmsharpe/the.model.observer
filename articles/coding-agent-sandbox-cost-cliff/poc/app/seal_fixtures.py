#!/usr/bin/env python3
"""Seal immutable file SHA-256 manifests and reference unified diffs for all 5 PoC task fixtures."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

POC_ROOT = Path(__file__).resolve().parents[1]
if str(POC_ROOT) not in sys.path:
    sys.path.insert(0, str(POC_ROOT))

from app.crypto_utils import canonical_file_sha256  # noqa: E402

TASKS_DIR = POC_ROOT / "data" / "tasks"

PROTECTED_CANDIDATES = [
    "pyproject.toml",
    "package.json",
    "tsconfig.json",
    "tests/test_public.py",
    "tests/public.test.ts",
]

FORBIDDEN_STARTUP_GLOBS = [
    "conftest.py",
    "**/conftest.py",
    "sitecustomize.py",
    "**/sitecustomize.py",
    "usercustomize.py",
    "*.pth",
    "**/*.pth",
]


def build_reference_diff(task_dir: Path, clean_src_files: dict[str, str]) -> str:
    with tempfile.TemporaryDirectory(prefix="seal_diff_") as tmp:
        work = Path(tmp)
        shutil.copytree(task_dir / "src", work / "src")
        subprocess.run(["git", "init", "-q"], cwd=work, check=True)
        subprocess.run(["git", "config", "user.email", "grader@sandbox.local"], cwd=work, check=True)
        subprocess.run(["git", "config", "user.name", "SandboxGrader"], cwd=work, check=True)
        subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=work, check=True)
        subprocess.run(["git", "add", "src"], cwd=work, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=work, check=True)

        for rel_path, content in clean_src_files.items():
            target = work / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.replace("\r\n", "\n").encode("utf-8"))

        res = subprocess.run(
            ["git", "diff", "--no-ext-diff", "--", "src"],
            cwd=work,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.replace("\r\n", "\n")


def seal_all_tasks() -> list[str]:
    sealed: list[str] = []
    for task_dir in sorted(TASKS_DIR.iterdir()):
        if not task_dir.is_dir():
            continue
        immutable_hashes: dict[str, str] = {}
        for rel in PROTECTED_CANDIDATES:
            candidate = task_dir / rel
            if candidate.is_file():
                # Normalize file on disk to LF so git diffs & cross-OS runs are deterministic
                lf_bytes = candidate.read_bytes().replace(b"\r\n", b"\n")
                candidate.write_bytes(lf_bytes)
                immutable_hashes[rel] = canonical_file_sha256(candidate)

        for src_file in sorted((task_dir / "src").rglob("*")):
            if src_file.is_file():
                src_file.write_bytes(src_file.read_bytes().replace(b"\r\n", b"\n"))

        manifest = {
            "task_id": task_dir.name,
            "allowed_diff_prefixes": ["src/"],
            "max_diff_bytes": 131072,
            "immutable_sha256": immutable_hashes,
            "forbidden_new_file_globs": FORBIDDEN_STARTUP_GLOBS,
        }
        (task_dir / "immutable_paths.json").write_bytes(
            (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
        )

        clean_spec_path = task_dir / "grader_vault" / "clean_files.json"
        if clean_spec_path.is_file():
            spec = json.loads(clean_spec_path.read_text(encoding="utf-8"))
            diff_text = build_reference_diff(task_dir, spec["clean_src_files"])
            (task_dir / "grader_vault" / "reference_patch.diff").write_bytes(diff_text.encode("utf-8"))

        sealed.append(task_dir.name)
    return sealed


if __name__ == "__main__":
    names = seal_all_tasks()
    print(f"Sealed {len(names)} task fixtures: {', '.join(names)}")
