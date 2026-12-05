"""全 YAML 文書・resolution の差分・移行時の失敗側の検査。"""

import json
from pathlib import Path

import pytest

from reusable_workflows.lockfile_age import check, run
from reusable_workflows.npm_registry import NpmRegistry
from reusable_workflows.pnpm_lockfile import Package, packages
from tests.unit.test_lockfile_age import NOW, RELEASE, FakeRegistry, lock
from tests.unit.test_npm_registry import FakeClient


def test_all_documents_contribute_packages_and_resolutions(tmp_path: Path) -> None:
    """Boot/env と project に同じ版があっても、異なる resolution は両方残す。"""
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text(
        "lockfileVersion: 9\npackages:\n  pkg@1.0.0:\n"
        "    resolution: {integrity: before}\n---\n"
        "lockfileVersion: 9\npackages:\n  pkg@1.0.0(peer@1):\n"
        "    resolution: {integrity: after}\n"
    )
    assert packages(path) == {
        Package("pkg@1.0.0", '{"integrity": "before"}'),
        Package("pkg@1.0.0", '{"integrity": "after"}'),
    }


def test_changed_integrity_is_checked_again(tmp_path: Path) -> None:
    """名前・版が同じでも integrity を変えたら新しい版と同じ検査をする。"""
    base = lock(tmp_path / "base", ["pkg@1.0.0"])
    head = tmp_path / "head"
    head.write_text(
        "lockfileVersion: 9\npackages:\n  pkg@1.0.0:\n"
        "    resolution: {integrity: changed}\n"
    )
    registry = FakeRegistry({"time": {"1.0.0": NOW.isoformat()}})
    assert run(registry, [str(head), "--base", str(base)], NOW) == 1
    assert registry.calls == ["pkg"]


@pytest.mark.parametrize("base_text", ["lockfileVersion: 8", "bad: ["])
def test_unreadable_base_checks_every_head_version_and_reports_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], base_text: str
) -> None:
    """Pnpm の移行・壊れた比較元でも head の全版を検査し、その理由を出す。"""
    base = tmp_path / "base"
    base.write_text(base_text)
    head = lock(tmp_path / "head", ["pkg@1.0.0"])
    registry = FakeRegistry({"time": {"1.0.0": RELEASE.isoformat()}})
    assert run(registry, [str(head), "--base", str(base)], NOW) == 0
    assert registry.calls == ["pkg"]
    assert "head の全版を検査" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    [
        "",
        "lockfileVersion: 9\npackages: {pkg@1.0.0: []}",
        "lockfileVersion: 9\npackages:\n  pkg@1.0.0:\n    resolution: {tarball: 1}",
    ],
)
def test_invalid_structure_explains_failure_on_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    """空の文書・壊れた package・tarball を理由付きで止める。"""
    path = tmp_path / "head"
    path.write_text(text)
    assert run(FakeRegistry(), [str(path)], NOW) == 1
    assert "lockfile を読めません" in capsys.readouterr().err


@pytest.mark.parametrize(
    "tarball",
    [
        "https://evil.example/pkg.tgz",
        "file:pkg.tgz",
        "http://registry.npmjs.org/pkg/-/pkg-1.0.0.tgz",
        "https://registry.npmjs.org.evil.example/pkg.tgz",
        "https://user@registry.npmjs.org/pkg/-/pkg-1.0.0.tgz",
        "https://registry.npmjs.org:8443/pkg/-/pkg-1.0.0.tgz",
        "https://registry.npmjs.org:bad/pkg.tgz",
    ],
)
def test_non_npm_tarball_is_not_checked_as_registry_version(tarball: str) -> None:
    """正常な名前・版のキーでも別の取得元は合格にしない。"""
    registry = FakeRegistry({"time": {"1.0.0": RELEASE.isoformat()}})
    failures = check(
        registry,
        {Package("pkg@1.0.0", json.dumps(dict[str, str](tarball=tarball)))},
        NOW,
    )
    assert "公開日時を確認できません" in failures[0]
    assert not registry.calls


def test_npm_tarball_uses_registry_publication() -> None:
    """npmjs.org の tarball は同じ registry の公開日時を確かめる。"""
    registry = FakeRegistry({"time": {"1.0.0": RELEASE.isoformat()}})
    assert (
        check(
            registry,
            {
                Package(
                    "pkg@1.0.0",
                    json.dumps(
                        dict[str, str](
                            tarball="https://registry.npmjs.org/pkg/-/pkg-1.0.0.tgz"
                        )
                    ),
                )
            },
            NOW,
        )
        == []
    )


def test_batch_keeps_checking_after_error_and_reuses_registry(tmp_path: Path) -> None:
    """1組が壊れていても残りを調べ、同じ package の取得は共有する。"""
    client = FakeClient({"time": {"1.0.0": RELEASE.isoformat()}})
    one = lock(tmp_path / "one", ["pkg@1.0.0"])
    two = lock(tmp_path / "two", ["pkg@1.0.0"])
    missing = str(tmp_path / "missing")
    args = [
        "--pair",
        missing,
        missing,
        "--pair",
        str(one),
        missing,
        "--pair",
        str(two),
        missing,
    ]
    assert run(NpmRegistry(client), args, NOW) == 1
    assert len(client.urls) == 1


def test_cli_requires_head_or_pairs() -> None:
    """入力が無い呼び出しは使い方のエラーを返す。"""
    with pytest.raises(SystemExit, match="2"):
        run(FakeRegistry(), [], NOW)


@pytest.mark.parametrize(
    "value", ["2026-11-16", "!!binary YQ==", "!!set {bad: null}", "&loop [*loop]"]
)
def test_non_json_resolution_reports_invalid_lockfile_and_checks_remaining_pairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    """Timestamp・binary・set・循環参照で traceback を出さず、残る組も調べる。"""
    bad = tmp_path / "bad"
    bad.write_text(
        "lockfileVersion: 9\npackages:\n  pkg@1.0.0:\n"
        f"    resolution: {{integrity: {value}}}\n"
    )
    good = lock(tmp_path / "good", ["pkg@1.0.0"])
    missing = str(tmp_path / "missing")
    registry = FakeRegistry({"time": {"1.0.0": RELEASE.isoformat()}})
    assert (
        run(registry, ["--pair", str(bad), missing, "--pair", str(good), missing], NOW)
        == 1
    )
    output = capsys.readouterr()
    assert "lockfile を読めません" in output.err
    assert str(bad) in output.err
    assert "Traceback" not in output.err
    assert "違反 0 件" in output.out
    assert registry.calls == ["pkg"]
