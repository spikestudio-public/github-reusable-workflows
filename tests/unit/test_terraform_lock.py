"""init -upgrade の読み方と、root module の判定の境界。"""

import pytest

from reusable_workflows import terraform_lock as tl


@pytest.mark.parametrize(
    ("script", "found"),
    [
        ("terraform init -upgrade", ["terraform init -upgrade"]),
        ("tofu init -input=false -upgrade", ["tofu init -input=false -upgrade"]),
        ("terragrunt run-all init -upgrade", ["terragrunt run-all init -upgrade"]),
        (
            "terragrunt run --all -- init -upgrade",
            ["terragrunt run --all -- init -upgrade"],
        ),
        (
            "terraform -chdir=infra init --upgrade",
            ["terraform -chdir=infra init --upgrade"],
        ),
        ("terraform init -upgrade=true", ["terraform init -upgrade=true"]),
        (
            "/usr/local/bin/terraform init -upgrade",
            ["/usr/local/bin/terraform init -upgrade"],
        ),
        ("cd infra && terraform init -upgrade || exit 1", ["terraform init -upgrade"]),
        (
            "terraform init \\\n  -input=false \\\n  -upgrade",
            ["terraform init -input=false -upgrade"],
        ),
        ("if terraform init -upgrade; then :; fi", ["terraform init -upgrade"]),
        ("mise exec -- terraform init -upgrade", ["terraform init -upgrade"]),
        (
            "export TF_CLI_ARGS_init='-input=false -upgrade'",
            ["TF_CLI_ARGS_init=-input=false -upgrade"],
        ),
        ("TF_CLI_ARGS=-upgrade terraform init", ["TF_CLI_ARGS=-upgrade"]),
        ("TF_CLI_ARGS_init+=' -upgrade'", ["TF_CLI_ARGS_init+= -upgrade"]),
        ("terraform init -up\\\ngrade", ["terraform init -upgrade"]),
    ],
)
def test_upgrade_inits_are_found(script: str, found: list[str]) -> None:
    """AC-34-1: init の後の -upgrade を、区切りや続けた行をまたいで見つける。"""
    assert list(tl.upgrade_inits(script)) == found


@pytest.mark.parametrize(
    "script",
    [
        "# terraform init -upgrade",
        "terraform init -input=false # -upgrade は使わない",
        'echo "terraform init -upgrade は使わない"',
        "echo terraform init -upgrade は使わない",
        "printf '%s\\n' terraform init -upgrade",
        "grep -r 'init -upgrade' .",
        "terraform init -upgrade=false",
        "terraform init -lockfile=readonly",
        "terraform providers lock -platform=linux_amd64",
        "terraform -upgrade init",
        "npm init -upgrade",
        "export TF_CLI_ARGS_plan=-upgrade",
        'echo "multi\nterraform init -upgrade" is quoted',
    ],
)
def test_comments_messages_and_other_commands_pass(script: str) -> None:
    """AC-34-2: コメント、echo と printf の引数、引用符の中、別のコマンドは通る。"""
    assert list(tl.upgrade_inits(script)) == []


@pytest.mark.parametrize(
    ("script", "found"),
    [
        ('echo "message\nend"; terraform init -upgrade', "terraform init -upgrade"),
        ("# explanation \\\nterraform init -upgrade", "terraform init -upgrade"),
        ("cat <<EOF\nx\nEOF\nterraform init -upgrade", "terraform init -upgrade"),
        ('echo "$(terraform init -upgrade)"', "terraform init -upgrade"),
        ("x=`terraform init -upgrade`", "terraform init -upgrade"),
        ("x=$( (cd a && terraform init -upgrade) )", "terraform init -upgrade"),
        ("cat <<EOF\n$(terraform init -upgrade)\nEOF", "terraform init -upgrade"),
        ("bash -c 'terraform init -upgrade'", "terraform init -upgrade"),
        ('sh -ec "cd infra && tofu init -upgrade"', "tofu init -upgrade"),
        ("bash <<'EOF'\nterraform init -upgrade\nEOF", "terraform init -upgrade"),
        (
            'echo "TF_CLI_ARGS_init=-upgrade" >> "$GITHUB_ENV"',
            "TF_CLI_ARGS_init=-upgrade",
        ),
        (
            'cat >> "$GITHUB_ENV" <<EOF\nTF_CLI_ARGS_init=-upgrade\nEOF',
            "TF_CLI_ARGS_init=-upgrade",
        ),
    ],
)
def test_executed_upgrades_across_lines_and_substitutions_are_found(
    script: str, found: str
) -> None:
    """AC-34-1: 文字列の後の行、$( ) と ` `、sh -c、GITHUB_ENV の代入を見つける。

    どの例も、偽の terraform を PATH に置いた bash で init -upgrade が動く。
    """
    assert list(tl.upgrade_inits(script)) == [found]


@pytest.mark.parametrize(
    "script",
    [
        'message="Do not run:\nterraform init -upgrade\n"',
        "echo 'line one\nline two\nterraform init -upgrade\nline four'",
        "cat <<EOF\nterraform init -upgrade\nEOF\necho done",
        "cat <<-EOF\n\tterraform init -upgrade\n\tEOF\necho done",
        "cat <<'EOF'\n$(terraform init -upgrade)\nEOF",
        'echo "TF_CLI_ARGS_init=-upgrade"',
        "if true; then echo terraform init -upgrade; fi",
        "bash scripts/x.sh",
    ],
)
def test_strings_and_heredoc_bodies_across_lines_pass(script: str) -> None:
    """AC-34-2: 行をまたぐ文字列と、cat に渡す heredoc の中身は動かないので通る。"""
    assert list(tl.upgrade_inits(script)) == []


def test_workflow_reads_steps_and_env_but_not_names() -> None:
    """AC-34-1, AC-34-2: workflow は run と env を読み、name や with は読まない。"""
    source = b"""
name: terraform init -upgrade
env:
  TF_CLI_ARGS_init: -upgrade
jobs:
  plan:
    env:
      TF_CLI_ARGS: -input=false
    container:
      image: x
      env:
        TF_CLI_ARGS: -upgrade
    steps:
      - name: Do not run terraform init -upgrade
        with:
          args: terraform init -upgrade
      - run: |
          # terraform init -upgrade
          terraform init -upgrade
        env:
          TF_CLI_ARGS_init: "-upgrade=false"
  call:
    uses: ./.github/workflows/x.yml
"""
    assert list(tl.workflow(source)) == [
        "TF_CLI_ARGS_init=-upgrade",
        "TF_CLI_ARGS=-upgrade",
        "terraform init -upgrade",
    ]


def test_action_taskfile_and_mise_read_their_commands() -> None:
    """AC-34-1: composite action、Task、mise の、コマンドと環境変数を書く欄を読む。"""
    action = b"runs:\n  using: composite\n  steps:\n    - run: tofu init -upgrade\n"
    assert list(tl.action(action)) == ["tofu init -upgrade"]
    taskfile = b"""
version: '3'
env:
  TF_CLI_ARGS_init: -upgrade
tasks:
  short: terraform init -upgrade
  listed:
    - terragrunt run-all init -upgrade
  full:
    desc: terraform init -upgrade
    cmd: terraform init -upgrade -input=false
    cmds:
      - cmd: tofu init -upgrade
      - task: short
      - defer: terraform init -upgrade
  checked:
    env:
      TF_CLI_ARGS: -upgrade
    preconditions:
      - sh: tofu init -upgrade
      - terraform init -upgrade
    cmds:
      - terraform plan
"""
    assert list(tl.taskfile(taskfile)) == [
        "TF_CLI_ARGS_init=-upgrade",
        "terraform init -upgrade",
        "terragrunt run-all init -upgrade",
        "terraform init -upgrade -input=false",
        "tofu init -upgrade",
        "terraform init -upgrade",
        "TF_CLI_ARGS=-upgrade",
        "tofu init -upgrade",
        "terraform init -upgrade",
    ]
    mise = b"""
[env]
TF_CLI_ARGS_init = "-upgrade"

[tasks]
short = "terraform init -upgrade"
listed = ["terraform fmt", "tofu init -upgrade"]

[tasks.full]
description = "terraform init -upgrade"
run = \"\"\"
terraform fmt
terragrunt run-all init -upgrade
\"\"\"

[tasks.env]
run = "terraform init"
env = { TF_CLI_ARGS = "-upgrade" }
"""
    assert list(tl.mise(mise)) == [
        "TF_CLI_ARGS_init=-upgrade",
        "terraform init -upgrade",
        "tofu init -upgrade",
        "terragrunt run-all init -upgrade",
        "TF_CLI_ARGS=-upgrade",
    ]


@pytest.mark.parametrize(
    ("reader", "source"),
    [
        (tl.workflow, b"jobs: [\n"),
        (tl.taskfile, b"tasks:\n  a: b: c\n"),
        (tl.mise, b"[x\n"),
    ],
)
def test_broken_config_files_raise(reader: tl.Reader, source: bytes) -> None:
    """構文を読めない設定ファイルは、読めないことを呼ぶ側へ伝える。"""
    with pytest.raises(tl.UnreadableError):
        list(reader(source))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".github/workflows/ci.yml", "workflow"),
        (".github/actions/setup/action.yaml", "action"),
        ("actions/setup/action.yml", "action"),
        ("action.yml", "action"),
        ("infra/Taskfile.yml", "taskfile"),
        ("mise.toml", "mise"),
        ("infra/.config/mise/config.toml", "mise"),
        ("scripts/init.sh", "shell"),
        (".mise/tasks/check/terraform", "shell"),
        ("infra/mise-tasks/plan", "shell"),
    ],
)
def test_reader_dispatches_by_path(path: str, expected: str) -> None:
    """check.sh が渡すパスを、その形式の読み方へ振り分ける。"""
    assert tl.reader(path).__name__ == expected


@pytest.mark.parametrize(
    "path", [".github/workflows/README.md", "docs/mise.md", "x.py"]
)
def test_reader_rejects_paths_check_sh_does_not_pass(path: str) -> None:
    """読み方の決まっていないパスは、黙って通さずに失敗にする。"""
    with pytest.raises(ValueError, match="形式ではありません"):
        tl.reader(path)


def hcl(*lines: str) -> bytes:
    """行を改行でつないだ .tf の中身を作る。"""
    return "".join(f"{line}\n" for line in lines).encode()


@pytest.mark.parametrize(
    "source",
    [
        hcl("terraform {", '  backend "s3" {}', "}"),
        hcl("terraform {", '  backend "local" { path = "x" }', "}"),
        hcl("terraform {", "  cloud {", '    organization = "o"', "  }", "}"),
        hcl(
            "# comment",
            "terraform {",
            '  required_version = ">= 1.0"',
            '  backend "gcs" {',
            '    bucket = "b"',
            "  }",
            "}",
        ),
        hcl(
            "locals {",
            "  x = <<_END",
            "}",
            "_END",
            "}",
            "terraform {",
            '  backend "s3" {}',
            "}",
        ),
        hcl(
            "locals {",
            '  x = "${jsonencode({a = "}"})}"',
            "}",
            "terraform {",
            "  cloud {}",
            "}",
        ),
        hcl(
            "locals {",
            '  x = "${a /* } " */}"',
            '  y = "${b # }',
            '  }"',
            "}",
            "terraform {",
            '  backend "s3" {}',
            "}",
        ),
        # hclsyntax は <<EOF の終わりの行も、前後の空白を除いて比べる。
        hcl(
            "locals {",
            "  x = <<EOT",
            "  }",
            "  EOT",
            "}",
            "terraform {",
            "  cloud {}",
            "}",
        ),
    ],
)
def test_backend_or_cloud_in_terraform_block_is_root(source: bytes) -> None:
    """AC-34-3: 最上位の terraform block の backend か cloud で root module とする。"""
    assert tl.declares_backend("main.tf", source)


@pytest.mark.parametrize(
    "source",
    [
        hcl(
            "terraform {",
            "  required_providers {",
            '    aws = { source = "hashicorp/aws" }',
            "  }",
            "}",
        ),
        hcl('provider "aws" {', '  region = "ap-northeast-1"', "}"),
        hcl('variable "backend" {}', 'resource "x" "backend" {}'),
        hcl(
            'module "m" {', '  source = "../m"', '  terraform = { backend = "s3" }', "}"
        ),
        hcl('resource "x" "y" {', "  terraform {", '    backend "s3" {}', "  }", "}"),
        hcl(
            '# terraform { backend "s3" {} }',
            "/* terraform {",
            ' backend "s3" {}',
            "} */",
        ),
        hcl(
            "locals {",
            "  s = <<-EOT",
            "    terraform {",
            '      backend "s3" {}',
            "    }",
            "  EOT",
            "}",
        ),
        hcl("locals {", '  s = "terraform { backend \\"s3\\" {} }"', "}"),
        hcl("terraform {", "  backend = {}", "}"),
    ],
)
def test_child_modules_and_mentions_are_not_root(source: bytes) -> None:
    """AC-34-4: provider だけの module と、文字列やコメントの backend を除く。"""
    assert not tl.declares_backend("main.tf", source)


@pytest.mark.parametrize(
    ("source", "root"),
    [
        ('{"terraform": {"backend": {"s3": {}}}}', True),
        ('{"terraform": [{"required_version": ">= 1"}, {"cloud": {}}]}', True),
        ('{"terraform": {"required_providers": {}}, "provider": {"aws": {}}}', False),
        ('{"resource": {}}', False),
        ('{"terraform": {"backend": null, "cloud": null}}', False),
    ],
)
def test_tf_json_root(source: str, *, root: bool) -> None:
    """AC-34-3, AC-34-4: .tf.json でも、terraform の backend か cloud で決める。"""
    assert tl.declares_backend("main.tf.json", source.encode()) is root


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("main.tf", b'terraform {\n  backend "s3" {\n'),
        ("main.tf", b'locals {\n  x = "unterminated\n}\n'),
        ("main.tf", b"locals {\n  x = <<EOT\nno end\n}\n"),
        ("main.tf", b"}\n"),
        ("main.tf", b"/* open\n"),
        ("main.tf", b"\xff\xfe"),
        ("main.tf", b"locals {\n  x = [1}\n]\n"),
        ("main.tf.json", b"{"),
        ("main.tf.json", b"[]"),
    ],
)
def test_unreadable_terraform_files_raise(name: str, source: bytes) -> None:
    """Root module かを決められないファイルを、root でないとはみなさない。"""
    with pytest.raises(tl.UnreadableError):
        tl.declares_backend(name, source)


@pytest.mark.parametrize(
    ("word", "upgrade"),
    [
        ("-upgrade", True),
        ("--upgrade", True),
        ("-upgrade=1", True),
        ("-upgrade=TRUE", True),
        ("-upgrade=false", False),
        ("-upgrade=0", False),
        ("upgrade", False),
        ("-upgraded", False),
    ],
)
def test_upgrade_flag_follows_go_flag_booleans(word: str, *, upgrade: bool) -> None:
    """Go の flag と同じく、false と読む値だけを upgrade しない値として扱う。"""
    assert tl.upgrade_flag(word) is upgrade


@pytest.mark.parametrize(
    ("source", "locked"),
    [
        (
            (
                b'provider "registry.terraform.io/hashicorp/aws" {\n'
                b'  version = "5.100.0"\n  hashes = ["h1:dummy"]\n}\n'
            ),
            True,
        ),
        (b"", False),
        (b'# This file is maintained automatically by "terraform init".\n', False),
        (b'terraform {\n  provider "x" {}\n}\n', False),
        (b'provider "x" {\n', False),
    ],
)
def test_lockfile_must_lock_a_provider(source: bytes, *, locked: bool) -> None:
    """AC-34-3: 最上位に provider block の無い lockfile は、無いものとみなす。"""
    assert tl.locks_providers(source) is locked


def test_parse_changes_keeps_both_paths_of_renames() -> None:
    """名前を変えたファイルは、変える前のパスと比べられるように両方を持つ。"""
    zero = "0" * 40
    raw = (
        f":100644 100644 {'a' * 40} {'b' * 40} R087\0old.sh\0new.sh\0"
        f":000000 100644 {zero} {'c' * 40} A\0added.sh\0"
    ).encode()
    assert [(c.old_path, c.path) for c in tl.parse_changes(raw)] == [
        ("old.sh", "new.sh"),
        ("added.sh", "added.sh"),
    ]
