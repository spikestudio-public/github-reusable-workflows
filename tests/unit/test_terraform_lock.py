"""root module の判定の境界。"""

from pathlib import Path, PurePosixPath

import pytest

from reusable_workflows import terraform_lock as tl
from reusable_workflows.terraform_lock import _check_directory


def hcl(*lines: str) -> bytes:
    """HCL の例を複数行で組み立てる。"""
    return "\n".join(lines).encode()


def test_changed_directories_preserves_both_sides_and_lockfile_deletion() -> None:
    """移動元と先を読み、作業ディレクトリと Terraform でないファイルは除く。"""
    changes = (
        b"D\0old/main.tf\0D\0old/.terraform.lock.hcl\0M\0old/other.tf\0"
        b"A\0new/main.tf.json\0A\0new/.terraform.lock.hcl\0"
        b"M\0new/.terraform/main.tf\0A\0.terragrunt-cache/main.tf\0"
        b"M\0README.md\0A\0main.tf\0"
    )
    assert tl.changed_directories(changes) == {
        PurePosixPath("old"): True,
        PurePosixPath("new"): False,
        PurePosixPath("."): False,
    }


@pytest.mark.parametrize(
    ("status", "diagnostic"),
    [
        (125, "Docker で Terraform を起動できませんでした"),
        (137, "時間切れかシグナルで中断"),
        (1, "初期化に失敗しました"),
    ],
)
def test_failed_init_reports_cause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
    diagnostic: str,
) -> None:
    """Docker の起動失敗と時間切れでは、lockfile の修正を求めない。"""
    snapshot = tmp_path / "snapshot"
    module = snapshot / "repo" / "infra"
    module.mkdir(parents=True)
    (module / "main.tf").write_bytes(hcl("terraform {", '  backend "local" {}', "}"))
    monkeypatch.setattr(tl, "_init", lambda *_: status)

    assert not _check_directory(
        snapshot, tmp_path / "cache", PurePosixPath("infra"), deleted=False
    )
    output = capsys.readouterr().out
    assert diagnostic in output
    assert (".terraform.lock.hcl がありません" in output) is (status == 1)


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
