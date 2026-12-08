"""AC-42: 実際の Git 履歴と zizmor で、配布する action の検査を確かめる。"""

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from tests.integration.test_terraform_lock_action import commit, git, write

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/zizmor-pinning/workflow.yml"
WORKFLOW = ".github/workflows/check.yml"
CHECK = ROOT / ".github/actions/zizmor-pinning/check.py"
PRIVATE = "spikestudio/github-reusable-workflows/.github/workflows/build.yml"
PUBLIC = "spikestudio-public/github-reusable-workflows/.github/workflows/build.yml"


def check(
    root: Path, base: str, head: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    """配布するスクリプトを、実物の zizmor と呼び出し元のリポジトリで動かす。"""
    # PATH 上のツールではなく、pytest と同じ仮想環境の uv.lock の版を使う。
    zizmor = Path(sysconfig.get_path("scripts")) / "zizmor"
    assert zizmor.is_file(), "mise run test:python から実行してください。"
    summary = root / "summary"
    result = subprocess.run(
        [sys.executable, "-I", str(CHECK), zizmor],
        cwd=root,
        env={
            **os.environ,
            "BASE": base,
            "HEAD": head,
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, summary.read_text() if summary.exists() else ""


def test_ac_42_1_2_3_reports_only_unpinned_references(tmp_path: Path) -> None:
    """指摘する参照のファイル・行・値を、annotation と summary の両方で確認する。"""
    git(tmp_path, "init")
    base = commit(tmp_path, "base")
    write(tmp_path, {WORKFLOW: FIXTURE.read_text()})
    head = commit(tmp_path, "workflow")
    result, summary = check(tmp_path, base, head)
    assert result.returncode == 1, result.stdout + result.stderr
    expected = {
        5: "example/workflows/.github/workflows/build.yml@main",
        7: "example/workflows/.github/workflows/build.yml@v1",
        15: f"{PRIVATE}@v12.0.0",
        17: f"{PUBLIC}@v12.0.0",
        19: f"{PRIVATE}@main",
        21: f"{PUBLIC}@main",
        24: "alpine:3.20",
        26: "docker://alpine:3.21",
    }
    annotations = [
        line for line in result.stdout.splitlines() if line.startswith("::error ")
    ]
    assert len(annotations) == len(expected)
    for number, reference in expected.items():
        prefix = f"::error file={WORKFLOW},line={number},"
        assert any(
            line.startswith(prefix) and reference in line for line in annotations
        ), result.stdout
        assert f"{WORKFLOW}:{number}:" in summary
        assert reference in summary


def test_ac_42_4_ignores_other_audits_and_unchanged_files(tmp_path: Path) -> None:
    """既存ファイルの未固定参照と、変更ファイルに対する他の audit は止めない。"""
    git(tmp_path, "init")
    write(tmp_path, {WORKFLOW: FIXTURE.read_text()})
    base = commit(tmp_path, "existing references")
    write(
        tmp_path,
        {
            ".github/workflows/other.yml": (
                "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
                "    steps:\n"
                "      - uses: actions/checkout@"
                "3d3c42e5aac5ba805825da76410c181273ba90b1\n"
            ),
        },
    )
    head = commit(tmp_path, "pinning is fine, persisted credentials are not")
    result, summary = check(tmp_path, base, head)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "::error" not in result.stdout
    assert "違反 0 件" in summary


@pytest.mark.parametrize("in_diff", [True, False])
def test_action_definitions_are_checked(tmp_path: Path, *, in_diff: bool) -> None:
    """差分と全件の両方で、.github の外にある action の定義も見る。"""
    git(tmp_path, "init")
    base = commit(tmp_path, "base")
    path = "actions/build/action.yaml"
    write(
        tmp_path,
        {path: "runs:\n  using: docker\n  image: docker://alpine:3.21\n"},
    )
    head = commit(tmp_path, "add action")
    result, summary = check(tmp_path, base if in_diff else "", head)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"::error file={path},line=3," in result.stdout
    assert "docker://alpine:3.21" in summary
