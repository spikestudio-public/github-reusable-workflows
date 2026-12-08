"""実際の Git 履歴から lockfile の差分を読み、Registry の応答で検査する。"""

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest

from reusable_workflows.terraform_provider_age import run

PATH = ".terraform.lock.hcl"
NOW = datetime(2026, 12, 15, tzinfo=UTC)
PROVIDER = "registry.terraform.io/hashicorp/random"
VERSION = "3.6.3"
OLD = "2026-12-04T23:59:59Z"
CUTOFF = "2026-12-04T19:00:00-05:00"


def git(repo: Path, *args: str) -> str:
    """一時リポジトリを操作する。"""
    return subprocess.check_output(
        [shutil.which("git") or "/usr/bin/git", "-C", str(repo), *args],
        text=True,
    ).strip()


def commit(repo: Path, message: str = "fixture") -> str:
    """作業ツリーをコミットし、SHA を返す。"""
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """コミットを作れる一時リポジトリ。"""
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    return tmp_path


def lock(
    version: str = VERSION,
    *,
    provider: str = PROVIDER,
    hashes: tuple[str, ...] = ("h1:a",),
) -> str:
    """Terraform の provider block を作る。"""
    checksums = ", ".join(f'"{value}"' for value in hashes)
    return (
        f'provider "{provider}" {{\n  version = "{version}"\n'
        f"  hashes = [{checksums}]\n}}\n"
    )


def registry(published: str | None, *, status: int = 200) -> httpx2.Client:
    """Registry の取得先を確かめ、指定した応答を返す。"""

    def reply(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "registry.terraform.io"
        assert request.url.path.startswith("/v1/providers/")
        namespace, name, version = request.url.path.split("/")[-3:]
        assert name in {"random", "datadog"}
        assert version == VERSION
        return httpx2.Response(
            status,
            json={
                "namespace": "DataDog" if namespace == "datadog" else namespace,
                "name": "DataDog" if name == "datadog" else name,
                "version": version,
                "published_at": published,
            },
        )

    return httpx2.Client(transport=httpx2.MockTransport(reply))


@pytest.mark.parametrize(
    ("provider", "response", "error"),
    [
        (PROVIDER, (OLD, 200), ""),
        ("registry.terraform.io/datadog/datadog", (OLD, 200), ""),
        (PROVIDER, (CUTOFF, 200), "HashiCorp の更新停止日"),
        ("registry.terraform.io/example/random", ("2026-12-08T00:00:00Z", 200), ""),
        (
            "registry.terraform.io/example/random",
            ("2026-12-08T00:00:01Z", 200),
            "7 日未満",
        ),
        (PROVIDER, (None, 200), "公開日時を確認できません"),
        (PROVIDER, ("2026-12-01T00:00:00", 200), "タイムゾーン"),
        (PROVIDER, (None, 503), "公開日時を確認できません"),
        ("registry.example.org/example/random", (OLD, 200), "公開日時を確認できません"),
    ],
)
def test_publication_policy(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    provider: str,
    response: tuple[str | None, int],
    error: str,
) -> None:
    """追加した版の 168 時間境界・HashiCorp の停止日・取得不能を検査する。"""
    base = commit(repo)
    nested = repo / "infra prod"
    nested.mkdir()
    (nested / PATH).write_text(lock(provider=provider))
    published, status = response
    with registry(published, status=status) as client:
        assert run(repo, base, commit(repo), client, NOW) == int(bool(error))
    if error:
        output = capsys.readouterr().err
        assert error in output
        assert f"infra prod/{PATH}" in output
        assert provider in output
        assert VERSION in output
        if error == "HashiCorp の更新停止日":
            assert "2026-12-05T00:00:00+00:00" in output


@pytest.mark.parametrize(
    ("before", "after", "checked"),
    [
        (None, None, False),
        (lock(), None, False),
        (lock(), lock(), False),
        (
            lock(),
            lock().replace("  hashes", '  constraints = ">= 3.0"\n  hashes'),
            False,
        ),
        (lock("3.6.2"), lock(), True),
        (lock(), lock(hashes=("h1:a", "h1:b")), True),
        (lock(), lock(hashes=("h1:b",)), True),
        (lock(hashes=("h1:a", "h1:b")), lock(), True),
        (lock(hashes=("h1:a", "h1:b")), lock(hashes=("h1:b", "h1:a")), False),
    ],
)
def test_changes_at_same_path(
    repo: Path, before: str | None, after: str | None, *, checked: bool
) -> None:
    """同じ版の hash の追加・置換・削除は再検査し、並べ替えは除く。"""
    path = repo / PATH
    if before is not None:
        path.write_text(before)
    base = commit(repo)
    if after is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(after)
    # この版を再検査した場合にだけ、HashiCorp の停止で落ちる。
    with registry(CUTOFF) as client:
        assert run(repo, base, commit(repo), client, NOW) == int(checked)


def test_compares_with_merge_base(repo: Path) -> None:
    """比較元の分岐後に追加した版は、PR の追加を免除しない。"""
    ancestor = commit(repo)
    (repo / PATH).write_text(lock())
    base = commit(repo)
    git(repo, "checkout", "--quiet", "--detach", ancestor)
    (repo / PATH).write_text(lock())
    head = commit(repo, "head adds the same version independently")
    with registry(CUTOFF) as client:
        assert run(repo, base, head, client, NOW) == 1


@pytest.mark.parametrize("invalid_sha", ["", "HEAD", "a" * 39, "b" * 40])
def test_invalid_commit_fails(repo: Path, invalid_sha: str) -> None:
    """有効な commit SHA が 2 つなければ差分なしとして通さない。"""
    base = commit(repo)
    with registry(OLD) as client:
        assert run(repo, base, invalid_sha, client, NOW) == 1
