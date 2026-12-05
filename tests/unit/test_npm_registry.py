"""HTTP を差し替えず、registry client の呼び出し口を fake にする。"""

import json
from dataclasses import dataclass

import httpx2
import pytest

from reusable_workflows.npm_registry import ATTEMPTS, AgeError, NpmRegistry


@dataclass
class FakeReply:
    """Client の応答。JSON の失敗もそのまま返す。"""

    payload: object

    def raise_for_status(self) -> None:
        """成功した応答。"""

    def json(self) -> object:
        """本文、またはデコード失敗。"""
        if isinstance(self.payload, json.JSONDecodeError):
            raise self.payload
        return self.payload


class FakeClient:
    """同じ client に来る呼び出しと応答の並びを記録する。"""

    def __init__(self, *results: object) -> None:
        """先頭から応答する。"""
        self.results = list(results)
        self.urls: list[str] = []

    def get(self, url: str) -> FakeReply:
        """通信せずに結果を返す。"""
        self.urls.append(url)
        value = self.results.pop(0)
        if isinstance(value, Exception):
            raise value
        return FakeReply(value)


def status_error(code: int) -> httpx2.HTTPStatusError:
    """Client が投げる HTTP ステータスの失敗。"""
    request = httpx2.Request("GET", "https://registry.npmjs.org/pkg")
    return httpx2.HTTPStatusError(
        str(code), request=request, response=httpx2.Response(code, request=request)
    )


def test_client_is_shared_and_only_time_is_cached() -> None:
    """Scoped 名をエスケープし、同じ package は取得1回で time だけ残す。"""
    client = FakeClient({"time": {"1.0.0": "date"}, "versions": {"large": True}})
    registry = NpmRegistry(client)
    assert registry.publication_times("@scope/pkg") == {"1.0.0": "date"}
    assert registry.publication_times("@scope/pkg") == {"1.0.0": "date"}
    assert client.urls == ["https://registry.npmjs.org/%40scope%2Fpkg"]
    assert registry.times == {"@scope/pkg": {"1.0.0": "date"}}


@pytest.mark.parametrize(
    "failure",
    [
        status_error(503),
        httpx2.ReadTimeout("timeout"),
        httpx2.DecodingError("invalid gzip"),
    ],
)
def test_temporary_failure_retries_then_succeeds(failure: Exception) -> None:
    """503・timeout・壊れた圧縮応答も同じ client で回数を限って読み直す。"""
    client = FakeClient(failure, failure, {"time": {}})
    pauses: list[float] = []
    assert NpmRegistry(client, pauses.append).publication_times("pkg") == {}
    assert len(client.urls) == ATTEMPTS
    assert pauses == [0.5, 1.0]


@pytest.mark.parametrize(
    "failure", [status_error(503), httpx2.DecodingError("invalid gzip")]
)
def test_retry_limit_stops_with_reason(failure: Exception) -> None:
    """一時的な失敗が3回続けば無限に待たずに理由を返す。"""
    client = FakeClient(*[failure for _ in range(ATTEMPTS)])
    with pytest.raises(AgeError, match=str(failure)):
        NpmRegistry(client, lambda _: None).publication_times("pkg")
    assert len(client.urls) == ATTEMPTS


@pytest.mark.parametrize(
    "failure", [status_error(404), json.JSONDecodeError("bad", "", 0)]
)
def test_permanent_failure_does_not_retry(failure: Exception) -> None:
    """404・不正な JSON は再試行で隠さず失敗にする。"""
    payload = failure if isinstance(failure, json.JSONDecodeError) else None
    client = FakeClient(payload) if payload else FakeClient(failure)
    with pytest.raises(AgeError):
        NpmRegistry(client).publication_times("missing")
    assert len(client.urls) == 1


def test_invalid_metadata_has_no_publication_times() -> None:
    """構造が違う応答では公開日時を確認できない。"""
    assert NpmRegistry(FakeClient([])).publication_times("pkg") is None
