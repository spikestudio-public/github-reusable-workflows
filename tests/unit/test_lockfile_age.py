"""公開日時の差分検査と CLI の境界。"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from reusable_workflows import lockfile_age as age
from reusable_workflows.npm_registry import AgeError
from reusable_workflows.pnpm_lockfile import Package

NOW = datetime(2026, 11, 16, tzinfo=UTC)
RELEASE = NOW - age.WAIT


class FakeRegistry:
    """パッケージ名ごとの公開情報を返す。"""

    def __init__(self, value: object = None) -> None:
        """返す公開情報と呼び出し記録を用意する。"""
        self.value = value
        self.calls: list[str] = []

    def publication_times(self, name: str) -> object:
        """呼び出しを記録し、公開情報または取得失敗を返す。"""
        self.calls.append(name)
        if isinstance(self.value, AgeError):
            raise self.value
        return self.value.get("time") if isinstance(self.value, dict) else self.value


def lock(path: Path, keys: list[str]) -> Path:
    """小さな lockfile を置く。"""
    rows = "".join(f"  {key!r}: {{}}\n" for key in keys)
    path.write_text(
        "lockfileVersion: '9.0'\npackages:\n" + rows
        if keys
        else "lockfileVersion: '9.0'\npackages: {}\n"
    )
    return path


@pytest.mark.parametrize(
    ("offset", "failed"),
    [
        (timedelta(microseconds=-1), True),
        (timedelta(), False),
        (timedelta(microseconds=1), False),
    ],
)
def test_seven_days_is_inclusive(offset: timedelta, *, failed: bool) -> None:
    """7 日ちょうどから通し、直前には公開日時と通る日時を出す。"""
    registry = FakeRegistry({"time": {"1.0.0": RELEASE.isoformat()}})
    result = age.check(registry, {Package("@scope/pkg@1.0.0")}, NOW + offset)
    assert bool(result) == failed
    if failed:
        assert "@scope/pkg@1.0.0" in result[0]
        assert RELEASE.isoformat() in result[0]
        assert NOW.isoformat() in result[0]


def test_only_new_versions_are_checked_and_peers_are_removed(tmp_path: Path) -> None:
    """Peer の変更だけでは増えず、同じ名前の新しい版だけ調べる。"""
    base = lock(tmp_path / "base", ["pkg@1.0.0(old@1)", "pkg@0.0.1"])
    head = lock(tmp_path / "head", ["pkg@1.0.0(new@1)", "pkg@2.0.0", "pkg@3.0.0"])
    registry = FakeRegistry(
        {"time": {"2.0.0": RELEASE.isoformat(), "3.0.0": RELEASE.isoformat()}}
    )
    assert age.run(registry, [str(head), "--base", str(base)], NOW) == 0
    assert registry.calls == ["pkg", "pkg"]


@pytest.mark.parametrize(
    "content",
    [
        "[]",
        "lockfileVersion: 8",
        "lockfileVersion: 10",
        "x: [",
        "lockfileVersion: 9\npackages: []",
        "lockfileVersion: 9\npackages: {1: {}}",
        "\udcff",
    ],
)
def test_unreadable_or_unsupported_lockfile_fails(tmp_path: Path, content: str) -> None:
    """非対応の版・不正な YAML・不正な構造・文字コードは合格にしない。"""
    path = tmp_path / "head"
    path.write_bytes(content.encode("utf-8", errors="surrogateescape"))
    assert age.run(FakeRegistry(), [str(path)], NOW) == 1


def test_missing_head_fails_but_missing_base_checks_the_whole_head(
    tmp_path: Path,
) -> None:
    """Head の不足は失敗、base の不足は head の全版を検査する。"""
    missing = tmp_path / "missing"
    assert age.run(FakeRegistry(), [str(missing)], NOW) == 1
    head = lock(tmp_path / "head", [])
    assert age.run(FakeRegistry(), [str(head), "--base", str(missing)], NOW) == 0


def test_empty_lockfile_can_omit_packages(tmp_path: Path) -> None:
    """依存の無い v9 の lockfile は検査対象なしで通る。"""
    path = tmp_path / "head"
    path.write_text("lockfileVersion: 9\n")
    assert age.run(FakeRegistry(), [str(path)], NOW) == 0


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"time": []},
        {"time": {}},
        {"time": {"1.0.0": 1}},
        {"time": {"1.0.0": "invalid"}},
        {"time": {"1.0.0": "2026-11-01"}},
        AgeError("registry unavailable"),
    ],
)
def test_missing_or_invalid_publication_fails(value: object) -> None:
    """Registry に無い版や不正な日時を理由付きで止める。"""
    result = age.check(FakeRegistry(value), {Package("pkg@1.0.0")}, NOW)
    assert len(result) == 1
    assert result[0].startswith("pkg@1.0.0: ")


@pytest.mark.parametrize(
    "key",
    [
        "https://example.com/pkg.tgz",
        "pkg@file:../x",
        "pkg@link:../x",
        "git@github.com:a/b",
        "pkg@latest",
    ],
)
def test_non_registry_sources_fail_with_reason(key: str) -> None:
    """公開日時を検証できない取得元は名前と理由を出して止める。"""
    registry = FakeRegistry()
    result = age.check(registry, {Package(key)}, NOW)
    assert result == [f"{key}: npm の名前@版ではなく公開日時を確認できません"]
    assert registry.calls == []


def test_new_lockfile_fails_and_reports_added_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Base が無ければ全版を検査し、違反は終了コードと出力に反映する。"""
    head = lock(tmp_path / "head", ["pkg@1.0.0"])
    assert (
        age.run(FakeRegistry({"time": {"1.0.0": NOW.isoformat()}}), [str(head)], NOW)
        == 1
    )
    assert "違反 1 件" in capsys.readouterr().out


def test_module_entrypoint_uses_clock_and_returns_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Module の入口も成功を終了コードで返す。"""
    head = lock(tmp_path / "head", [])
    monkeypatch.setattr(sys, "argv", ["lockfile-age", str(head)])
    with pytest.raises(SystemExit, match="0"):
        age.main()
