"""コマンドを、テストの環境のまま別のプロセスとして起動する。"""

import os
import subprocess
import sys
from pathlib import Path


def run_cli(module: str, cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    """reusable_workflows.<module> を別のプロセスで起動する。"""
    env = dict(os.environ)
    env.pop("GITHUB_ACTIONS", None)
    return subprocess.run(
        [sys.executable, "-m", f"reusable_workflows.{module}", *argv],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
