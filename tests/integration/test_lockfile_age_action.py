"""Composite action のシェルを実際の git 履歴・CLI で動かす。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

EXIT_USAGE = 2
LOCKFILES = 2
ROOT = Path(__file__).resolve().parents[2]


def git(root: Path, *args: str) -> str:
    """試験用の一時リポジトリを操作する。"""
    return subprocess.run(
        [shutil.which("git") or "/usr/bin/git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.parametrize("scenario", ["unchanged", "old", "invalid"])
def test_changed_lockfiles_are_all_checked_and_invalid_heads_fail(
    tmp_path: Path, scenario: str
) -> None:
    """差分なしは Summary、複数の古い版は成功、不正な lockfile は理由付きで失敗。"""
    git(tmp_path, "init")
    base = commit(tmp_path, "base")
    if scenario != "unchanged":
        for name in ["one", "space and $shell"]:
            directory = tmp_path / name
            directory.mkdir()
            (directory / "pnpm-lock.yaml").write_text(
                "lockfileVersion: 8\n"
                if scenario == "invalid"
                else "lockfileVersion: 9\npackages:\n  is-number@7.0.0: {}\n"
            )
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == int(scenario == "invalid"), (
        result.stdout + result.stderr
    )
    if scenario == "invalid":
        assert "lockfile を読めません" in result.stderr
        assert "lockfileVersion 9" in result.stderr
    if scenario == "unchanged":
        assert "検査した lockfile はありません" in (tmp_path / "summary").read_text()
    else:
        assert result.stdout.count("検査する lockfile:") == LOCKFILES


def commit(root: Path, message: str) -> str:
    """試験のファイル変更をコミットする。"""
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def action(root: Path, base: str, head: str) -> subprocess.CompletedProcess[str]:
    """呼び出し元の uv 設定・環境変数を信用しない action を実行する。"""
    return subprocess.run(
        [
            shutil.which("bash") or "/bin/bash",
            str(ROOT / ".github/actions/lockfile-age/check.sh"),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "BASE": base,
            "HEAD": head,
            "GITHUB_STEP_SUMMARY": str(root / "summary"),
            "UV_PYTHON": "attacker-controlled-python",
            "UV_PYTHON_INSTALL_MIRROR": "file:///attacker-controlled-mirror",
        },
    )


@pytest.mark.parametrize("config", ["uv.toml", "pyproject.toml"])
def test_valid_base_and_pr_uv_settings_cannot_replace_python(
    tmp_path: Path, config: str
) -> None:
    """2つの既存 lockfile を更新し、不正な PR の uv 設定を読まずに通す。"""
    git(tmp_path, "init")
    paths = [tmp_path / "pnpm-lock.yaml", tmp_path / "nested/pnpm-lock.yaml"]
    paths[1].parent.mkdir()
    for path in paths:
        path.write_text("lockfileVersion: 9\npackages:\n  is-number@6.0.0: {}\n")
    base = commit(tmp_path, "base")
    for path in paths:
        path.write_text("lockfileVersion: 9\npackages:\n  is-number@7.0.0: {}\n")
    prefix = "[tool.uv]\n" if config == "pyproject.toml" else ""
    (tmp_path / config).write_text(prefix + "python-install-mirror = 123\n")
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("新しく入った 1 版") == LOCKFILES
    assert "base を読めない" not in result.stdout
    assert "attacker-controlled" not in result.stderr


def test_base_branch_changes_are_not_counted_as_pr_changes(tmp_path: Path) -> None:
    """分岐後の base の修正を、PR が壊れた lockfile を足した変更と誤認しない。"""
    git(tmp_path, "init")
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: 8\n")
    common = commit(tmp_path, "common")
    path.write_text("lockfileVersion: 9\n")
    base = commit(tmp_path, "base advanced")
    git(tmp_path, "checkout", "-b", "pr", common)
    (tmp_path / "README.md").write_text("unrelated PR\n")
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "検査した lockfile はありません" in (tmp_path / "summary").read_text()


def test_missing_or_invalid_commit_inputs_explain_failure(tmp_path: Path) -> None:
    """不足した SHA を無言で失敗させず、必要な入力を stderr に出す。"""
    result = action(tmp_path, "", "invalid")
    assert result.returncode == EXIT_USAGE
    assert "BASE と HEAD に40桁のコミット SHA が必要" in result.stderr


def test_symlinked_base_is_not_parsed_as_a_lockfile(tmp_path: Path) -> None:
    """Base のリンク先名が YAML でも比較元にせず、head の全版を調べる。"""
    git(tmp_path, "init")
    path = tmp_path / "pnpm-lock.yaml"
    path.symlink_to('{"lockfileVersion":9,"packages":{"is-number@7.0.0":{}}}')
    base = commit(tmp_path, "base")
    path.unlink()
    path.write_text("lockfileVersion: 9\npackages:\n  is-number@7.0.0: {}\n")
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "head の全版を検査" in result.stdout
    assert "新しく入った 1 版" in result.stdout


@pytest.mark.parametrize("target", ["missing", '{"lockfileVersion":9}'])
def test_symlink_heads_fail_even_when_link_name_is_valid_yaml(
    tmp_path: Path, target: str
) -> None:
    """リンク先名を空の lockfile と解釈せず拒否し、残る通常ファイルは検査する。"""
    git(tmp_path, "init")
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: 9\n")
    base = commit(tmp_path, "base")
    path.unlink()
    path.symlink_to(target)
    if target != "missing":
        (tmp_path / target).write_text(
            "lockfileVersion: 9\npackages:\n  pnpm@12.21.0: {}\n"
        )
        other = tmp_path / "other/pnpm-lock.yaml"
        other.parent.mkdir()
        other.write_text("lockfileVersion: 9\npackages:\n  is-number@7.0.0: {}\n")
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "pnpm-lock.yaml は通常ファイルではありません" in result.stderr
    if target != "missing":
        assert "新しく入った 1 版" in result.stdout
