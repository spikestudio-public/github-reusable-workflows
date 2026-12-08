"""Composite action のシェルを、実際の git の履歴と CLI で動かす。"""

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

EXIT_USAGE = 2
ROOT = Path(__file__).resolve().parents[2]
BACKEND = 'terraform {\n  backend "s3" {}\n}\n'
CHILD = 'terraform {\n  required_providers {\n    aws = {}\n  }\n}\nprovider "aws" {}\n'
LOCK = (
    '# This file is maintained automatically by "terraform init".\n'
    'provider "registry.terraform.io/hashicorp/aws" {\n'
    '  version = "5.100.0"\n'
    '  hashes = ["h1:dummy"]\n'
    "}\n"
)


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


@pytest.mark.parametrize(
    ("path", "text", "command"),
    [
        (
            ".github/workflows/plan.yml",
            (
                "on: push\njobs:\n  plan:\n    runs-on: x\n    steps:\n"
                "      - run: |\n          terraform init \\\n            -upgrade\n"
            ),
            "terraform init -upgrade",
        ),
        (
            ".github/actions/setup/action.yml",
            (
                "runs:\n  using: composite\n  steps:\n"
                "    - run: tofu init -upgrade\n      shell: bash\n"
            ),
            "tofu init -upgrade",
        ),
        ("scripts/init.sh", "set -e\nterragrunt run-all init -upgrade\n", None),
        ("infra/mise.toml", '[tasks.init]\nrun = "terraform init -upgrade"\n', None),
        (".mise/tasks/init", "#!/bin/sh\nterraform init -upgrade\n", None),
        (
            "Taskfile.yml",
            "tasks:\n  init:\n    cmds:\n      - tofu init -upgrade\n",
            None,
        ),
        (
            "actions/setup/action.yml",
            (
                "runs:\n  using: composite\n  steps:\n"
                "    - run: terraform init -upgrade\n      shell: bash\n"
            ),
            "terraform init -upgrade",
        ),
        (
            ".github/workflows/env.yml",
            "on: push\nenv:\n  TF_CLI_ARGS_init: -upgrade\njobs: {}\n",
            "TF_CLI_ARGS_init=-upgrade",
        ),
    ],
)
def test_added_upgrade_init_fails_with_file_and_command(
    tmp_path: Path, path: str, text: str, command: str | None
) -> None:
    """AC-34-1: workflow、action、スクリプト、mise、Task に足すと失敗する。"""
    result = change(tmp_path, {"README.md": "x\n"}, {path: text})
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"{path}: init -upgrade を足しています" in result.stdout
    assert (command or "init -upgrade") in result.stdout
    assert "違反 1 件" in result.stdout


def test_comments_messages_and_existing_upgrades_pass(tmp_path: Path) -> None:
    """AC-34-2: コメントと echo と文字列、比較元に既にある init -upgrade は通る。"""
    script = "# terraform init -upgrade\nterraform init -upgrade\n"
    workflow = (
        "on: push\njobs:\n  plan:\n    name: terraform init -upgrade を使わない\n"
        "    runs-on: x\n    steps:\n"
        "      - run: echo 'terraform init -upgrade は使わない'\n"
    )
    result = change(
        tmp_path,
        {"scripts/init.sh": script},
        {
            "scripts/init.sh": "set -e\n" + script,
            "scripts/moved.sh": "# 移した: terraform init -upgrade\n",
            ".github/workflows/plan.yml": workflow,
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "違反 0 件" in result.stdout


def test_root_module_without_lockfile_fails(tmp_path: Path) -> None:
    """AC-34-3: lockfile の無い、backend を書いた root module を変えると失敗する。"""
    result = change(
        tmp_path,
        {"envs/prod/backend.tf": BACKEND, "envs/stg/backend.tf": BACKEND},
        {"envs/prod/main.tf": 'resource "x" "y" {}\n'},
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "envs/prod: backend か cloud を書いた root module" in result.stdout
    assert "envs/stg" not in result.stdout


def test_deleting_lockfile_of_root_module_fails(tmp_path: Path) -> None:
    """AC-34-3: root module の .terraform.lock.hcl を消すと失敗する。"""
    result = change(
        tmp_path,
        {"backend.tf": BACKEND, ".terraform.lock.hcl": LOCK},
        {".terraform.lock.hcl": None},
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "リポジトリの直下: backend か cloud を書いた root module" in result.stdout


def _empty(path: Path) -> None:
    path.write_text("")


def _comment_only(path: Path) -> None:
    path.write_text(LOCK.splitlines()[0] + "\n")


def _symlink(path: Path) -> None:
    (path.parent / "lock.hcl").write_text(LOCK)
    path.symlink_to("lock.hcl")


def _directory(path: Path) -> None:
    path.mkdir()
    (path / "x").write_text(LOCK)


@pytest.mark.parametrize("make", [_empty, _comment_only, _symlink, _directory])
def test_lockfile_that_locks_no_provider_fails(
    tmp_path: Path, make: Callable[[Path], None]
) -> None:
    """AC-34-3: 空、コメントだけ、symlink、ディレクトリの lockfile は無いとみなす。"""
    git(tmp_path, "init")
    write(tmp_path, {"envs/prod/backend.tf": BACKEND})
    make(tmp_path / "envs/prod" / ".terraform.lock.hcl")
    base = commit(tmp_path, "base")
    write(tmp_path, {"envs/prod/main.tf": 'resource "x" "y" {}\n'})
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "envs/prod: backend か cloud を書いた root module" in result.stdout
    assert "provider の版を固定していません" in result.stdout


def test_root_module_with_lockfile_and_tf_json_pass(tmp_path: Path) -> None:
    """AC-34-3: lockfile を一緒にコミットした root module は通る。"""
    result = change(
        tmp_path,
        {"README.md": "x\n"},
        {
            "envs/prod/main.tf.json": '{"terraform": {"cloud": {}}}',
            "envs/prod/.terraform.lock.hcl": LOCK,
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_child_modules_and_deleted_root_modules_pass(tmp_path: Path) -> None:
    """AC-34-4: provider だけを書いた child module と、消した root module は通る。"""
    result = change(
        tmp_path,
        {
            "modules/dns/versions.tf": CHILD,
            "envs/old/backend.tf": BACKEND,
            "envs/old/main.tf": 'module "dns" {\n  source = "../../modules/dns"\n}\n',
        },
        {
            "modules/dns/main.tf": 'resource "aws_route53_zone" "z" {}\n',
            "modules/newrelic/main.tf": CHILD,
            "envs/old/backend.tf": None,
            "envs/old/main.tf": None,
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "違反 0 件" in result.stdout


SCRIPT = "".join(f"echo step {n}\n" for n in range(8)) + "terraform init -upgrade\n"


def test_renamed_script_keeps_its_existing_upgrade(tmp_path: Path) -> None:
    """AC-34-2: 名前を変えただけのスクリプトの init -upgrade は、足したとみなさない。"""
    result = change(
        tmp_path,
        {"scripts/old.sh": SCRIPT},
        {"scripts/old.sh": None, "scripts/new.sh": SCRIPT + "echo done\n"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "違反 0 件" in result.stdout


def test_upgrade_moved_to_another_file_fails(tmp_path: Path) -> None:
    """AC-34-1: 別のファイルへ移した init -upgrade は、移した先で足したとみなす。"""
    result = change(
        tmp_path,
        {"scripts/a.sh": SCRIPT},
        {
            "scripts/a.sh": SCRIPT.replace("terraform init -upgrade\n", ""),
            "scripts/b.sh": "terraform init -upgrade\n",
        },
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "scripts/b.sh: init -upgrade を足しています" in result.stdout
    assert "違反 1 件" in result.stdout


def test_unchanged_terraform_and_command_files_skip_python(tmp_path: Path) -> None:
    """AC-34-4: 関係するファイルを変えない PR は、Python を動かさずに通る。"""
    result = change(
        tmp_path,
        {"envs/prod/backend.tf": BACKEND},
        {
            "README.md": "terraform init -upgrade\n",
            "docs/x.yml": "run: tofu init -upgrade\n",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "変更はありません" in (tmp_path / "summary").read_text()
    assert "attacker-controlled" not in result.stderr


def test_unreadable_files(tmp_path: Path) -> None:
    """読めない Taskfile はコマンド無しとみなし、読めない .tf は失敗にする。"""
    result = change(
        tmp_path,
        {"README.md": "x\n"},
        {"Taskfile.yml": "tasks:\n  a: b: c\n", "envs/prod/main.tf": "terraform {\n"},
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Taskfile.yml: 構文を読めないので" in result.stdout
    assert "envs/prod: Terraform のファイルを読めません" in result.stderr


def test_base_branch_changes_are_not_counted_as_pr_changes(tmp_path: Path) -> None:
    """分岐後の base の変更を、PR が足した init -upgrade とみなさない。"""
    git(tmp_path, "init")
    write(tmp_path, {"README.md": "x\n"})
    common = commit(tmp_path, "common")
    write(tmp_path, {"scripts/init.sh": "terraform init -upgrade\n"})
    base = commit(tmp_path, "base advanced")
    git(tmp_path, "checkout", "-b", "pr", common)
    write(tmp_path, {"README.md": "y\n"})
    result = action(tmp_path, base, commit(tmp_path, "head"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "変更はありません" in (tmp_path / "summary").read_text()


def test_missing_or_invalid_commit_inputs_explain_failure(tmp_path: Path) -> None:
    """AC-34-5: 40 桁の SHA がそろわなければ、必要な入力を stderr に出して失敗する。"""
    result = action(tmp_path, "", "invalid")
    assert result.returncode == EXIT_USAGE
    assert "BASE と HEAD に40桁のコミット SHA が必要" in result.stderr
