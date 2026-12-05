"""pnpm v9 の全 YAML 文書を読み、名前・版・resolution を比較する。"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from reusable_workflows.json_value import Json
from reusable_workflows.npm_registry import AgeError

LOADER: "type[yaml.SafeLoader | yaml.CSafeLoader]" = getattr(
    yaml, "CSafeLoader", yaml.SafeLoader
)


@dataclass(frozen=True, order=True)
class Package:
    """同じ名前・版でも resolution が変われば別の追加として扱う。"""

    key: str
    resolution: str = "{}"

    @property
    def tarball(self) -> str:
        """検証済みの resolution から取得元を読む。二重に保持しない。"""
        resolution: dict[str, Json] = json.loads(self.resolution)
        return _tarball(resolution)


def _object(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        message = "mapping が必要です"
        raise AgeError(message)
    return value


def _package(key: str, value: Json) -> Package:
    resolution = _object(_object(value).get("resolution", {}))
    _tarball(resolution)
    return Package(key.split("(", 1)[0], json.dumps(resolution, sort_keys=True))


def _tarball(resolution: dict[str, Json]) -> str:
    tarball = resolution.get("tarball", "")
    if not isinstance(tarball, str):
        message = "tarball は文字列が必要です"
        raise AgeError(message)
    return tarball


def packages(path: Path) -> set[Package]:
    """Boot/env 文書と project 文書をそれぞれ読み、全パッケージを集める。"""
    try:
        documents: list[Json] = list(
            yaml.load_all(path.read_text(encoding="utf-8"), Loader=LOADER)
        )
        return _documents(documents)
    except (
        OSError,
        UnicodeError,
        yaml.YAMLError,
        AgeError,
        TypeError,
        ValueError,
    ) as error:
        message = f"{path}: lockfile を読めません: {error}"
        raise AgeError(message) from error


def _documents(documents: list[Json]) -> set[Package]:
    if not documents:
        message = "YAML 文書がありません"
        raise AgeError(message)
    result: set[Package] = set()
    for document in documents:
        data = _object(document)
        if not re.fullmatch(r"9(?:\.\d+)?", str(data.get("lockfileVersion"))):
            message = "lockfileVersion 9 系だけに対応しています"
            raise AgeError(message)
        result.update(
            _package(key, value)
            for key, value in _object(data.get("packages", {})).items()
        )
    return result
