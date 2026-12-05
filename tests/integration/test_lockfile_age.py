"""npm の実 API と CLI の終了コードを確かめる。"""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx2

from reusable_workflows.lockfile_age import published
from reusable_workflows.npm_registry import NpmRegistry
from tests.integration.cli import run_cli


def test_registry_returns_scoped_package_publication() -> None:
    """Npm の公開情報から scoped package の既知の版を読める。"""
    with httpx2.Client(timeout=30) as client:
        data = NpmRegistry(client).publication_times("@types/node")
    assert published(data, "22.0.0") < datetime(2025, 1, 1, tzinfo=UTC)


def test_cli_accepts_old_new_version_and_no_changes(tmp_path: Path) -> None:
    """新規 lockfile の古い版と差分なしを CLI から通せる。"""
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: '9.0'\npackages:\n  is-number@7.0.0: {}\n")
    for argv in [(str(path),), (str(path), "--base", str(path))]:
        result = run_cli("lockfile_age", tmp_path, *argv)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "違反 0 件" in result.stdout


def test_cli_rejects_invalid_lockfile(tmp_path: Path) -> None:
    """非対応の版は CLI の利用者にも理由と失敗を返す。"""
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: 8\n")
    result = run_cli("lockfile_age", tmp_path, str(path))
    assert result.returncode == 1
    assert "lockfileVersion 9" in result.stderr


def test_lockfile_reader_works_without_optional_yaml_c_extension(
    tmp_path: Path,
) -> None:
    """C 拡張が無くても型注釈で落ちず、Python の SafeLoader で読める。"""
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: 9\n")
    script = (
        "import sys, yaml; yaml.__dict__.pop('CSafeLoader', None); "
        "from pathlib import Path; "
        "from reusable_workflows.pnpm_lockfile import packages; "
        "print(len(packages(Path(sys.argv[1]))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0"
