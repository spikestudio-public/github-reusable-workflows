"""例外のファイルを読む CLI の出力と終了コードを確かめる。"""

from pathlib import Path

from tests.integration.cli import run_cli

VALID = "GHSA-2345-6789-cfgh"
OTHER = "GHSA-cfgh-2345-6789"


def test_cli_prints_allow_ghsas_and_writes_summary(tmp_path: Path) -> None:
    """例外の id をカンマ区切りで出し、Job Summary に一覧を書く。"""
    path = tmp_path / "exceptions.yml"
    path.write_text(
        f"version: 1\nallow-ghsas:\n  - id: {VALID}\n    reason: a\n"
        f"  - id: {OTHER}\n    reason: b\n",
        encoding="utf-8",
    )
    summary = tmp_path / "summary.md"
    result = run_cli(
        "dependency_review_exceptions",
        tmp_path,
        str(path),
        env={"GITHUB_STEP_SUMMARY": str(summary)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"{VALID},{OTHER}"
    assert f"`{OTHER}`: b" in summary.read_text(encoding="utf-8")


def test_cli_treats_missing_file_as_no_exceptions(tmp_path: Path) -> None:
    """ファイルが無いリポジトリは例外 0 件。"""
    result = run_cli(
        "dependency_review_exceptions", tmp_path, str(tmp_path / "none.yml")
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_cli_fails_on_invalid_file(tmp_path: Path) -> None:
    """形が違うファイルは失敗にし、検査していないものを通さない。"""
    path = tmp_path / "exceptions.yml"
    path.write_text("version: 1\nwarn-only: true\n", encoding="utf-8")
    result = run_cli("dependency_review_exceptions", tmp_path, str(path))
    assert result.returncode == 1
    assert "知らない項目" in result.stderr
