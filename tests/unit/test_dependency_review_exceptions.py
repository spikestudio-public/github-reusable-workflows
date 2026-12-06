"""Dependency Review の例外のファイルの形を確かめる。"""

import pytest

from reusable_workflows.dependency_review_exceptions import (
    AllowedAdvisory,
    ExceptionsError,
    parse,
    summary,
)

VALID = "GHSA-2345-6789-cfgh"


def test_reads_exceptions_with_reasons() -> None:
    """Id と reason の組を読む。"""
    text = f"version: 1\nallow-ghsas:\n  - id: {VALID}\n    reason: 修正版が無い\n"
    assert parse(text) == [AllowedAdvisory(VALID, "修正版が無い")]


def test_empty_list_has_no_exceptions() -> None:
    """allow-ghsas が無い・空なら例外 0 件。"""
    assert parse("version: 1\n") == []
    assert parse("version: 1\nallow-ghsas: []\n") == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- a\n", "mapping"),
        ("allow-ghsas: []\n", "version: 1"),
        ("version: 2\n", "version: 1"),
        ("version: true\n", "version: 1"),
        ("version: 1.0\n", "version: 1"),
        ("version: true\nversion: 1\n", "同じキー"),
        ("base: &b {version: 1}\n<<: *b\n", "マージキー"),
        (
            (
                f"version: 1\nallow-ghsas:\n  - id: {VALID}\n"
                "    reason: a\n    reason: b\n"
            ),
            "同じキー",
        ),
        ("", "mapping"),
        ("  \n", "mapping"),
        ("version: 1\nfail-on-severity: critical\n", "知らない項目"),
        ("version: 1\nwarn-only: true\n", "知らない項目"),
        ("version: 1\n7: x\nother: y\n", "知らない項目があります: 7, other"),
        ("version: 1\nallow-ghsas: GHSA-2345-6789-cfgh\n", "list"),
        (f"version: 1\nallow-ghsas:\n  - {VALID}\n", "1 件目"),
        (
            "version: 1\nallow-ghsas:\n  - id: GHSA-1111-1111-1111\n    reason: x\n",
            "形ではありません",
        ),
        (f"version: 1\nallow-ghsas:\n  - id: {VALID}\n    reason: ' '\n", "reason"),
        (f"version: 1\nallow-ghsas:\n  - id: {VALID}\n", "1 件目"),
        (
            (
                f"version: 1\nallow-ghsas:\n  - id: {VALID}\n    reason: a\n"
                f"  - id: {VALID}\n    reason: b\n"
            ),
            "重複",
        ),
        ("version: 1\nallow-ghsas: [\n", "YAML"),
    ],
)
def test_rejects_invalid_files(text: str, message: str) -> None:
    """形が違うファイルは、理由を添えて止める（検査の設定を弱める項目も含む）。"""
    with pytest.raises(ExceptionsError, match=message):
        parse(text)


def test_summary_lists_exceptions_or_says_none() -> None:
    """Job Summary に一覧か、例外が無いことを書く。"""
    assert "例外はありません" in summary([])
    assert f"`{VALID}`: 修正版が無い" in summary(
        [AllowedAdvisory(VALID, "修正版が無い")]
    )
