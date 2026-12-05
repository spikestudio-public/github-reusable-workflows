"""npm の公開日時だけを保持し、接続を共有して一時的な失敗を再試行する。"""

import json
import time
from collections.abc import Callable
from typing import Protocol
from urllib.parse import quote

import httpx2

ATTEMPTS = 3
TRANSIENT = {408, 429, 500, 502, 503, 504}


class AgeError(Exception):
    """検査を完了できない入力・公開情報。"""


class Reply(Protocol):
    """Registry client が返す応答。"""

    def raise_for_status(self) -> object:
        """HTTP の失敗を伝える。"""
        ...

    def json(self) -> object:
        """パッケージ情報を返す。"""
        ...


class MetadataClient(Protocol):
    """公開 registry を読む client の呼び出し口。"""

    def get(self, url: str) -> Reply:
        """パッケージの情報を取得する。"""
        ...


class NpmRegistry:
    """Client の接続と、パッケージごとの time を使い回す。"""

    def __init__(
        self, client: MetadataClient, pause: Callable[[float], None] = time.sleep
    ) -> None:
        """Client の寿命は呼び出し元が管理する。"""
        self.client = client
        self.pause = pause
        self.times: dict[str, object] = {}

    def publication_times(self, name: str) -> object:
        """最大3回で取得し、大きい packument は保持しない。"""
        if name not in self.times:
            data = self._read(name)
            self.times[name] = data.get("time") if isinstance(data, dict) else None
        return self.times[name]

    def _read(self, name: str) -> object:
        url = f"https://registry.npmjs.org/{quote(name, safe='')}"
        attempt = 0
        while True:
            attempt += 1
            try:
                reply = self.client.get(url)
                reply.raise_for_status()
                return reply.json()
            except (
                httpx2.TransportError,
                httpx2.HTTPStatusError,
                httpx2.DecodingError,
            ) as error:
                transient = (
                    not isinstance(error, httpx2.HTTPStatusError)
                    or error.response.status_code in TRANSIENT
                )
                if not transient or attempt == ATTEMPTS:
                    raise AgeError(str(error)) from error
                self.pause(0.5 * attempt)
            except json.JSONDecodeError as error:
                raise AgeError(str(error)) from error
