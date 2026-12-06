"""各リポジトリの Dependency Review の例外のファイルを読み、allow-ghsas の値を作る。

ファイルは `.github/dependency-review-exceptions.yml` に置き、PR のマージ先（base）の
commit から読む。PR の変更後を読むと、脆弱な依存を足す PR の中で例外も足せてしまうため。

形:

    version: 1
    allow-ghsas:
      - id: GHSA-xxxx-xxxx-xxxx
        reason: 直せる版が無い。修正版が出たら外す

ファイルが無いときは例外 0 件とする。形が違うとき（空のファイルを含む）は、
検査できなかったとして失敗する。
"""

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from reusable_workflows.output import say

PATH = ".github/dependency-review-exceptions.yml"
# GitHub Advisory Database の ID。GHSA- に続く 4 文字の組が 3 つ。
# 使う文字は GitHub の決まりに従う。
GHSA = re.compile(r"GHSA(-[23456789cfghjmpqrvwx]{4}){3}")


class _UniqueKeyLoader(yaml.SafeLoader):
    """同じ mapping に同じキーがあれば止める SafeLoader。

    後のキーが前のキーを黙って上書きしないようにする。
    """


def _construct_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode
) -> dict[object, object]:
    # マージキー（<<）は展開すると重複を見分けにくくなり、
    # 例外のファイルで使う理由も無いので止める。
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            msg = "マージキー（<<）は使えません。"
            raise yaml.constructor.ConstructorError(
                None, None, msg, key_node.start_mark
            )
    keys: set[object] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node)
        if key in keys:
            msg = f"同じキーが 2 回あります: {key}"
            raise yaml.constructor.ConstructorError(
                None, None, msg, key_node.start_mark
            )
        keys.add(key)
    return loader.construct_mapping(node, deep=True)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


class ExceptionsError(Exception):
    """例外のファイルの形が違う。"""


@dataclass(frozen=True)
class AllowedAdvisory:
    """通す advisory と、その理由。"""

    id: str
    reason: str


def parse(text: str) -> list[AllowedAdvisory]:
    """例外のファイルの中身を読み、形を確かめる。"""
    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader の派生
    except yaml.YAMLError as error:
        msg = f"YAML として読めません: {error}"
        raise ExceptionsError(msg) from error
    if not isinstance(data, dict):
        msg = "最上位は version と allow-ghsas を持つ mapping にします。"
        raise ExceptionsError(msg)
    unknown = sorted(set(data) - {"version", "allow-ghsas"}, key=str)
    if unknown:
        msg = f"知らない項目があります: {', '.join(map(str, unknown))}"
        raise ExceptionsError(msg)
    version = data.get("version")
    # True や 1.0 も == 1 になるので、型も確かめる。
    if type(version) is not int or version != 1:
        msg = "version: 1 を書きます。"
        raise ExceptionsError(msg)
    entries = data.get("allow-ghsas")
    if entries is None:
        return []
    if not isinstance(entries, list):
        msg = "allow-ghsas は、id と reason を持つ項目の list にします。"
        raise ExceptionsError(msg)
    result: list[AllowedAdvisory] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        result.append(_entry(index, entry, seen))
    return result


def _entry(index: int, entry: object, seen: set[str]) -> AllowedAdvisory:
    if not isinstance(entry, dict) or set(entry) != {"id", "reason"}:
        msg = (
            f"allow-ghsas の {index} 件目は、id と reason だけを持つ mapping にします。"
        )
        raise ExceptionsError(msg)
    advisory, reason = entry["id"], entry["reason"]
    if not isinstance(advisory, str) or not GHSA.fullmatch(advisory):
        msg = (
            f"allow-ghsas の {index} 件目の id が"
            f" GHSA-xxxx-xxxx-xxxx の形ではありません: {advisory}"
        )
        raise ExceptionsError(msg)
    if not isinstance(reason, str) or not reason.strip():
        msg = f"allow-ghsas の {index} 件目（{advisory}）に reason を書きます。"
        raise ExceptionsError(msg)
    if advisory in seen:
        msg = f"allow-ghsas の id が重複しています: {advisory}"
        raise ExceptionsError(msg)
    seen.add(advisory)
    return AllowedAdvisory(advisory, reason.strip())


def summary(exceptions: list[AllowedAdvisory]) -> str:
    """Job Summary に書く、例外の一覧。"""
    lines = ["## Dependency Review の例外", ""]
    if not exceptions:
        lines.append(f"例外はありません（マージ先の `{PATH}`）。")
    for item in exceptions:
        reason = item.reason.replace("\n", " ")
        lines.append(f"- `{item.id}`: {reason}")
    return "\n".join(lines) + "\n"


def run(argv: list[str]) -> int:
    """例外のファイル（無ければ例外 0 件）を読み、allow-ghsas の値を標準出力に書く。"""
    if len(argv) != 1:
        say("使い方: dependency-review-exceptions <例外のファイル>", error=True)
        return 2
    path = Path(argv[0])
    try:
        # ファイルが無いときだけ例外 0 件にする。
        # 空・空白だけのファイルは形が違うものとして止める。
        exceptions = parse(path.read_text(encoding="utf-8")) if path.exists() else []
    except ExceptionsError as error:
        say(f"{PATH} の形が違います: {error}", error=True)
        return 1
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as stream:
            stream.write(summary(exceptions))
    say(",".join(item.id for item in exceptions))
    return 0


def main() -> None:
    """コマンドラインの入口。"""
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
