"""コマンドを、テストの環境のまま別のプロセスとして起動する。"""

import os
import subprocess
import sys
from pathlib import Path


def run_cli(
    module: str, cwd: Path, *argv: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """reusable_workflows.<module> を別のプロセスで起動する。env は足す環境変数。"""
    environ = dict(os.environ)
    environ.pop("GITHUB_ACTIONS", None)
    environ.pop("GITHUB_STEP_SUMMARY", None)
    environ.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", f"reusable_workflows.{module}", *argv],
        cwd=cwd,
        env=environ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
