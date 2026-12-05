"""pnpm v9 の差分に入った版を、npm の公開日時から 7 日待つ。"""

import argparse
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import httpx2

from reusable_workflows.npm_registry import AgeError, NpmRegistry
from reusable_workflows.output import say
from reusable_workflows.pnpm_lockfile import Package, packages

WAIT = timedelta(days=7)
PACKAGE = re.compile(
    r"(@[^/@\s]+/[^/@\s]+|[^/@:\s]+)@(\d+\.\d+\.\d+(?:-[\w.-]+)?(?:\+[\w.-]+)?)"
)


class Registry(Protocol):
    """公開情報を読む呼び出し口。"""

    def publication_times(self, name: str) -> object:
        """Npm registry の time（版ごとの公開日時）だけを返す。"""
        ...


def published(times: object, version: str) -> datetime:
    """Registry の time にある、タイムゾーン付きの公開日時を読む。"""
    value = times.get(version) if isinstance(times, dict) else None
    if not isinstance(value, str):
        message = "registry に版の公開日時がありません"
        raise AgeError(message)
    try:
        result = datetime.fromisoformat(value)
    except ValueError as error:
        message = f"公開日時が不正です: {value}"
        raise AgeError(message) from error
    if result.tzinfo is None:
        message = f"公開日時にタイムゾーンがありません: {value}"
        raise AgeError(message)
    return result.astimezone(UTC)


def _npm_tarball(url: str) -> bool:
    """URL として読み、https の registry.npmjs.org を指すかを確かめる。"""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == "registry.npmjs.org"
        and port in {None, 443}
        and not parts.username
        and not parts.password
    )


def check(registry: Registry, added: set[Package], now: datetime) -> list[str]:
    """追加された全ての版を調べ、止める理由を並べる。"""
    failures: list[str] = []
    for package in sorted(added):
        key = package.key
        if package.tarball and not _npm_tarball(package.tarball):
            failures.append(
                f"{key}: npmjs.org 以外の tarball は公開日時を確認できません"
            )
            continue
        match = PACKAGE.fullmatch(key)
        if match is None:
            failures.append(f"{key}: npm の名前@版ではなく公開日時を確認できません")
            continue
        name, version = match.groups()
        try:
            release = published(registry.publication_times(name), version)
        except AgeError as error:
            failures.append(f"{key}: {error}")
            continue
        eligible = release + WAIT
        if now < eligible:
            failures.append(
                f"{name}@{version}: 公開日時 {release.isoformat()} / "
                f"通る日時 {eligible.isoformat()}（公開から 7 日未満）"
            )
    return failures


def _check_pair(
    registry: Registry, head: Path, base: Path | None, now: datetime
) -> int:
    """1組の lockfile の全ての追加版を検査する。"""
    try:
        previous: set[Package] = set()
        if base is not None:
            try:
                previous = packages(base)
            except AgeError as error:
                # 比較元が読めなくても全版を調べれば、未検査の追加版は残らない。
                say(f"base を読めないため head の全版を検査します: {error}")
        added = packages(head) - previous
        failures = check(registry, added, now)
    except AgeError as error:
        say(f"lockfile-age: {error}", error=True)
        return 1
    for failure in failures:
        say(failure)
    say(f"新しく入った {len(added)} 版を検査しました。違反 {len(failures)} 件。")
    return int(bool(failures))


def run(registry: Registry, argv: list[str], now: datetime) -> int:
    """複数組も1回で検査し、registry の接続と公開日時を共有する。"""
    parser = argparse.ArgumentParser(prog="lockfile-age")
    parser.add_argument("head", type=Path, nargs="?")
    parser.add_argument("--base", type=Path)
    parser.add_argument("--pair", type=Path, nargs=2, action="append")
    args = parser.parse_args(argv)
    head: Path | None = args.head
    base: Path | None = args.base
    raw_pairs: list[list[Path]] | None = args.pair
    pairs: list[tuple[Path, Path | None]] = [(p[0], p[1]) for p in (raw_pairs or [])]
    if head is not None:
        pairs.insert(0, (head, base))
    if not pairs:
        parser.error("head または --pair HEAD BASE が必要です")
    results = [_check_pair(registry, head, base, now) for head, base in pairs]
    return int(any(results))


def main() -> None:
    """コマンドラインの入口。"""
    with httpx2.Client(timeout=30, trust_env=False) as client:
        result = run(NpmRegistry(client), sys.argv[1:], datetime.now(UTC))
    sys.exit(result)


if __name__ == "__main__":
    main()
