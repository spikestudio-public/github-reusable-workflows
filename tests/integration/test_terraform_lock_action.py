"""Composite action のシェルを、実際の git の履歴と CLI で動かす。"""

import os
import shutil
import signal
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from reusable_workflows.terraform_lock import INIT_COMMAND, _init

EXIT_USAGE = 2
ROOT = Path(__file__).resolve().parents[2]
BACKEND = 'terraform {\n  backend "s3" {}\n}\n'
PROVIDER = 'provider "random" {}\n'
LOCKFILE = "infra/.terraform.lock.hcl"
LOCK = (ROOT / "tests/fixtures/terraform-lock/random.lock.hcl").read_text()


def git(root: Path, *args: str) -> str:
    """試験用の一時リポジトリを操作する。"""
    return subprocess.run(
        [shutil.which("git") or "/usr/bin/git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def write(root: Path, files: dict[str, str | None]) -> None:
    """ファイルを書く。None のファイルは消す。"""
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)


def commit(root: Path, message: str) -> str:
    """試験のファイル変更をコミットする。"""
    git(root, "add", "-A", ".")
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
            str(ROOT / ".github/actions/terraform-lock/check.sh"),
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
        },
    )


def change(
    root: Path, before: dict[str, str | None], after: dict[str, str | None]
) -> subprocess.CompletedProcess[str]:
    """Before を比較元、after を重ねた状態を head にして検査する。"""
    git(root, "init")
    write(root, before)
    base = commit(root, "base")
    write(root, after)
    return action(root, base, commit(root, "head"))


def test_ac_49_1_deleting_root_lockfile_fails(tmp_path: Path) -> None:
    """Provider を使わなくなった場合も、残った root から lockfile を消すと止める。"""
    result = change(
        tmp_path,
        {"infra/main.tf": BACKEND, LOCKFILE: LOCK},
        {LOCKFILE: None},
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "'infra': .terraform.lock.hcl がありません" in result.stdout


def test_ac_49_2_adding_provider_without_lock_entry_fails(tmp_path: Path) -> None:
    """別の provider を固定済みでも、新しい provider の固定がなければ止める。"""
    main = BACKEND + (
        "terraform {\n  required_providers {\n"
        '    random = { source = "hashicorp/random", version = "3.7.2" }\n'
        '    null = { source = "hashicorp/null", version = "3.2.3" }\n'
        "  }\n}\n"
    )
    result = change(
        tmp_path,
        {"infra/main.tf": BACKEND + PROVIDER, LOCKFILE: LOCK},
        {"infra/main.tf": main},
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Provider dependency changes detected" in result.stdout
    assert (tmp_path / LOCKFILE).read_text() == LOCK


def test_ac_49_2_compatible_constraint_change_passes(tmp_path: Path) -> None:
    """固定版が新しい条件に合えば、lockfile の constraints が古くても通す。"""
    main = BACKEND + (
        "terraform {\n  required_providers {\n"
        '    random = { source = "hashicorp/random", version = "= 3.7.2" }\n'
        "  }\n}\n"
    )
    result = change(
        tmp_path,
        {"infra/main.tf": main, LOCKFILE: LOCK},
        {"infra/main.tf": main.replace("= 3.7.2", ">= 3.7.2")},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Terraform has been successfully initialized" in result.stdout
    assert (tmp_path / LOCKFILE).read_text() == LOCK


@pytest.mark.parametrize(
    ("files", "runs_init"),
    [
        ({"README.md": "変更\n"}, False),
        ({"modules/child/main.tf": PROVIDER}, False),
        ({"infra/main.tf": BACKEND}, True),
        (
            {
                "infra/cloud.tf.json": '{"terraform":{"cloud":'
                '{"organization":"test","workspaces":{"name":"test"}}}}',
            },
            True,
        ),
    ],
)
def test_ac_49_3_unrelated_child_and_providerless_changes_pass(
    tmp_path: Path, files: dict[str, str | None], *, runs_init: bool
) -> None:
    """外部 provider がない backend と cloud は認証や lockfile なしで通る。"""
    result = change(tmp_path, {}, files)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("Terraform has been successfully initialized" in result.stdout) is runs_init


def test_ac_49_3_symlink_in_child_module_passes(tmp_path: Path) -> None:
    """別のディレクトリにある provider 定義への symlink は backend と扱わない。"""
    git(tmp_path, "init")
    write(tmp_path, {"shared/versions.tf": PROVIDER, "child/main.tf": ""})
    (tmp_path / "child/versions.tf").symlink_to("../shared/versions.tf")
    base = commit(tmp_path, "base")
    write(tmp_path, {"child/main.tf": "# change\n"})
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "terraform init -lockfile=readonly" not in result.stdout


def test_linked_backend_is_checked(tmp_path: Path) -> None:
    """リポジトリ内の共有ファイルが backend を定義する場合も root として扱う。"""
    git(tmp_path, "init")
    write(
        tmp_path,
        {"shared/backend.tf": BACKEND, "infra/main.tf": "", LOCKFILE: LOCK},
    )
    (tmp_path / "infra/backend.tf").symlink_to("../shared/backend.tf")
    base = commit(tmp_path, "base")
    write(tmp_path, {LOCKFILE: None})
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "'infra': .terraform.lock.hcl がありません" in result.stdout


@pytest.mark.parametrize(
    ("target", "diagnostic"),
    [
        ("missing.tf", "リンク先を開けません"),
        ("/dev/null", "リンク先がリポジトリの外にあります"),
        ("../shared", "リンク先が通常のファイルではありません"),
    ],
)
def test_unreadable_symlink_does_not_skip_check(
    tmp_path: Path, target: str, diagnostic: str
) -> None:
    """リンク先を読めない構成を、backend の無い構成として通さない。"""
    git(tmp_path, "init")
    base = commit(tmp_path, "base")
    write(tmp_path, {"infra/main.tf": "", "shared/README.md": ""})
    (tmp_path / "infra/backend.tf").symlink_to(target)
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert diagnostic in result.stdout


def test_ac_49_4_init_environment_cannot_override_readonly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """チェックの環境変数から init の引数を追加できない。"""
    monkeypatch.setenv("TF_CLI_ARGS_init", "-upgrade")
    result = change(tmp_path, {}, {"infra/main.tf": BACKEND + PROVIDER, LOCKFILE: LOCK})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Reusing version 3.7.2" in result.stdout
    assert (tmp_path / LOCKFILE).read_text() == LOCK


def test_container_init_enforces_timeout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """応答しない module 取得を実際の Terraform で中断し、終了コードを区別する。"""
    snapshot = tmp_path / "snapshot"
    source = "http://127.0.0.1:8765/slow.tar.gz"
    write(
        snapshot,
        {
            "repo/main.tf": f'module "slow" {{ source = "{source}" }}\n',
            "hold": "#!/bin/sh\nsleep 60\n",
        },
    )
    (snapshot / "hold").chmod(0o755)
    cache = tmp_path / "cache"
    cache.mkdir()

    # 同じコンテナに、HTTP リクエストを受けても応答しない取得先を用意する。
    serve_then_init = (
        "busybox nc -lk -p 8765 -s 127.0.0.1 -e /input/hold &\n"
        "until busybox nc -z 127.0.0.1 8765; do sleep 0.1; done\n"
        'exec "$@"'
    )
    status = _init(
        snapshot,
        cache,
        PurePosixPath(),
        timeout=3,
        command=("/bin/sh", "-c", serve_then_init, "fixture", *INIT_COMMAND),
    )
    assert status == 128 + signal.SIGKILL
    assert f"Downloading {source}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("module", "diagnostic"),
    [
        (
            (
                'module "private" {\n  source = "git::https://github.com'
                '/spikestudio/github-reusable-workflows.git"\n}\n'
            ),
            "Failed to download module",
        ),
        (
            'terraform {\n  required_version = "< 1.0.0"\n}\n',
            "Unsupported Terraform Core version",
        ),
    ],
)
def test_ac_49_5_unavailable_module_or_incompatible_version_fails(
    tmp_path: Path, module: str, diagnostic: str
) -> None:
    """認証の無い init と固定の Terraform で検査できなければ通さない。"""
    result = change(tmp_path, {}, {"infra/main.tf": BACKEND + module})
    assert result.returncode == 1, result.stdout + result.stderr
    assert diagnostic in result.stdout
    assert "'infra': 初期化に失敗しました" in result.stdout


@pytest.mark.parametrize(("base", "head"), [("", "a" * 40), ("a" * 40, "main")])
def test_ac_49_6_both_shas_are_required(tmp_path: Path, base: str, head: str) -> None:
    """比較元と検査対象の両方を 40 桁の SHA で渡す。"""
    git(tmp_path, "init")
    result = action(tmp_path, base, head)
    assert result.returncode == EXIT_USAGE
    assert "SHA が必要です" in result.stderr
