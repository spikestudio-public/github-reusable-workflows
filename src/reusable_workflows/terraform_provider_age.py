"""Terraform lockfile の差分に入った provider の公開日時を検査する。"""

import argparse
import re
import shutil
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import hcl2
import httpx2
from lark.exceptions import LarkError

from reusable_workflows.output import say

WAIT = timedelta(days=7)
HASHICORP_CUTOFF = datetime(2026, 12, 5, tzinfo=UTC)
REGISTRY = "registry.terraform.io"
REGULAR_MODES = {b"100644", b"100755"}
SHA = re.compile(r"[0-9a-fA-F]{40}")
PROVIDER_PART = re.compile(r"[a-z0-9][a-z0-9-]*")
VERSION = re.compile(r"[0-9][a-zA-Z0-9.+-]*")
HCL_OPTIONS = hcl2.SerializationOptions(with_comments=False)

type Selection = tuple[str, frozenset[str]]


class CheckError(Exception):
    """Git・lockfile・公開日時を検査できない。"""


def _git(repo: Path, *args: str) -> bytes:
    # Git に渡す SHA は検証済みか Git 自身が返した値。パスは repo にだけ渡す。
    return subprocess.run(  # noqa: S603
        [shutil.which("git") or "/usr/bin/git", "-C", str(repo), *args],
        check=True,
        stdout=subprocess.PIPE,
    ).stdout


def _selections(blob: bytes) -> dict[str, Selection]:
    data = hcl2.loads(blob.decode(), serialization_options=HCL_OPTIONS)
    blocks = data.get("provider", [])
    if set(data) - {"provider"} or not isinstance(blocks, list):
        message = "lockfile には provider block だけを書いてください"
        raise CheckError(message)
    selections: dict[str, Selection] = {}
    for block in blocks:
        if not isinstance(block, dict) or len(block) != 1:
            message = "provider block の形式が不正です"
            raise CheckError(message)
        label, fields = next(iter(block.items()))
        provider = _literal(label).lower()
        if (
            provider in selections
            or not isinstance(fields, dict)
            or fields.get("__is_block__") is not True
        ):
            message = f"provider block が不正または重複しています: {provider!r}"
            raise CheckError(message)
        hashes = fields.get("hashes", [])
        if not isinstance(hashes, list):
            message = f"hashes が不正です: {provider!r}"
            raise CheckError(message)
        selections[provider] = (
            _literal(fields.get("version")),
            frozenset(_literal(value) for value in hashes),
        )
    return selections


def _literal(value: object) -> str:
    if not isinstance(value, str) or not (
        value.startswith('"') and value.endswith('"')
    ):
        message = "provider のアドレス・版・hash は引用符で囲んだ文字列が必要です"
        raise CheckError(message)
    return value[1:-1]


def _changes(repo: Path, base: str, head: str) -> dict[tuple[str, str], list[str]]:
    for commit in (base, head):
        if not SHA.fullmatch(commit):
            message = "base と head に 40 桁の commit SHA が必要です"
            raise CheckError(message)
        resolved = _git(repo, "rev-parse", "--verify", f"{commit.lower()}^{{commit}}")
        if resolved.decode().strip() != commit.lower():
            message = f"commit の SHA ではありません: {commit}"
            raise CheckError(message)
    ancestor = _git(repo, "merge-base", base.lower(), head.lower()).decode().strip()
    diff = _git(
        repo,
        "diff",
        "--raw",
        "--no-abbrev",
        "-z",
        "--no-renames",
        "--diff-filter=AMT",
        ancestor,
        head.lower(),
        "--",
        ":(glob)**/.terraform.lock.hcl",
    )
    # --raw -z は変更のメタデータとパスを NUL 区切りで交互に返す。
    records = iter(diff.split(b"\0")[:-1])
    changed: dict[tuple[str, str], list[str]] = defaultdict(list)
    for metadata, path_bytes in zip(records, records, strict=True):
        old_mode, new_mode, old_oid, new_oid, _ = metadata[1:].split()
        path = repr(path_bytes.decode(errors="backslashreplace"))
        if new_mode not in REGULAR_MODES:
            message = f"{path}: lockfile は通常ファイルにしてください"
            raise CheckError(message)
        try:
            current = _selections(_git(repo, "cat-file", "blob", new_oid.decode()))
            previous = (
                _selections(_git(repo, "cat-file", "blob", old_oid.decode()))
                if old_mode in REGULAR_MODES
                else {}
            )
        except (CheckError, LarkError, UnicodeError) as error:
            message = f"{path}: lockfile を検査できません: {str(error)!r}"
            raise CheckError(message) from error
        for provider, selection in current.items():
            if selection != previous.get(provider):
                changed[provider, selection[0]].append(path)
    return changed


def _publication(client: httpx2.Client, provider: str, version: str) -> datetime:
    host, _, remainder = provider.partition("/")
    namespace, _, name = remainder.partition("/")
    if (
        host != REGISTRY
        or not PROVIDER_PART.fullmatch(namespace)
        or not PROVIDER_PART.fullmatch(name)
        or not VERSION.fullmatch(version)
    ):
        message = f"{REGISTRY} の provider と版を指定してください"
        raise CheckError(message)
    response = client.get(
        f"https://{REGISTRY}/v1/providers/{namespace}/{name}/{version}"
    )
    response.raise_for_status()
    data = response.json()
    if (
        not isinstance(data, dict)
        or not isinstance(reported_namespace := data.get("namespace"), str)
        or reported_namespace.lower() != namespace
        or not isinstance(reported_name := data.get("name"), str)
        or reported_name.lower() != name
        or data.get("version") != version
        or not isinstance(value := data.get("published_at"), str)
    ):
        message = "Registry の応答に指定した版の公開日時がありません"
        raise CheckError(message)
    published = datetime.fromisoformat(value)
    if published.tzinfo is None:
        message = "Registry の公開日時にタイムゾーンがありません"
        raise CheckError(message)
    return published.astimezone(UTC)


def run(repo: Path, base: str, head: str, client: httpx2.Client, now: datetime) -> int:
    """変更された版と hash を調べ、違反または検査不能なら 1 を返す。"""
    try:
        changed = _changes(repo, base, head)
    except (CheckError, OSError, subprocess.CalledProcessError) as error:
        say(f"terraform-provider-age: {error}", error=True)
        return 1
    failed = False
    for (provider, version), paths in sorted(changed.items()):
        try:
            released = _publication(client, provider, version)
            if (
                provider.startswith(f"{REGISTRY}/hashicorp/")
                and released >= HASHICORP_CUTOFF
            ):
                reason = f"HashiCorp の更新停止日 {HASHICORP_CUTOFF.date()} UTC 以降"
            elif now < released + WAIT:
                reason = (
                    f"公開から 7 日未満（通る日時: {(released + WAIT).isoformat()}）"
                )
            else:
                continue
            detail = f"公開日時: {released.isoformat()} / {reason}"
        except (CheckError, httpx2.HTTPError, ValueError, OverflowError) as error:
            detail = f"公開日時を確認できません: {str(error)!r}"
        for path in paths:
            say(f"{path}: {provider!r} @ {version!r}: {detail}", error=True)
        failed = True
    if not failed:
        say(f"確認した Terraform provider の版は {len(changed)} 種類です。")
    return int(failed)


def main() -> None:
    """Action が指定したリポジトリの commit を検査する。"""
    parser = argparse.ArgumentParser(prog="terraform-provider-age")
    parser.add_argument("repo", type=Path)
    parser.add_argument("base")
    parser.add_argument("head")
    args = parser.parse_args()
    with httpx2.Client(timeout=10.0, follow_redirects=False) as client:
        raise SystemExit(
            run(args.repo, args.base, args.head, client, datetime.now(UTC))
        )
