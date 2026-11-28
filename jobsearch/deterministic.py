"""Commands that do not need an LLM: thin wrappers around the existing tools.

The scripts under ``tools/`` and ``salary_lookup.py`` are executed as
subprocesses, exactly as the framework documents them, so their behaviour and
names stay untouched.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Sequence

from .errors import JobSearchError


def run_script(root: Path, script: str, args: Sequence[object] = ()) -> int:
    """Run *script* (relative to *root*) with *args* and return its exit code."""
    script_path = (root / script).resolve()
    if not script_path.exists():
        raise JobSearchError(
            f"script tidak ditemukan: {script}",
            hint=f"Cari di dalam repo: {root}",
        )
    command = [sys.executable, str(script_path), *(str(arg) for arg in args)]
    return subprocess.run(command, cwd=str(root), check=False).returncode


def _resolve_pdf(root: Path, pdf: str | Path) -> Path:
    path = Path(pdf).expanduser()
    if not path.is_absolute():
        path = root / path
    return path


def report(root: Path, args: Sequence[object] = ()) -> int:
    return run_script(root, "tools/html_report.py", args)


def verify(root: Path, pdf: str | Path, args: Sequence[object] = ()) -> int:
    pdf_path = _resolve_pdf(root, pdf)
    code = run_script(root, "tools/verify_pdf.py", [pdf_path, *args])
    layout = root / "tools/verify_layout.py"
    if layout.exists():
        layout_code = run_script(root, "tools/verify_layout.py", [pdf_path])
        code = code or layout_code
    return code


def salary(root: Path, args: Sequence[object] = ()) -> int:
    return run_script(root, "salary_lookup.py", args)
