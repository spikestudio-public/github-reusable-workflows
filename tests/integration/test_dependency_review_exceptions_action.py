"""例外を読む action のシェルを、偽の curl と本物の CLI で動かす。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
GITHUB_TREE = "c" * 40
BLOB = "d" * 40
VALID = "GHSA-2345-6789-cfgh"
API = "https://api.example/repos/owner/repo"
# 偽の curl。URL から応答を選び、-o のファイルに本文を書き、HTTP の状態コードを出す。
FAKE_CURL = f"""#!/usr/bin/env bash
out=""; url=""
while (($#)); do
  case "$1" in
    -o) out=$2; shift 2 ;;
    -w|-H|--max-time) shift 2 ;;
    -*) shift ;;
    *) url=$1; shift ;;
  esac
done
echo "$url" >> "$CALLS"
reply() {{ printf '%s' "$1" > "$out"; printf '%s' "$2"; }}
case "$url" in
  */git/ref/*) reply "$REF_BODY" "$REF_CODE" ;;
  */commits/*) reply "$COMMIT_BODY" "$COMMIT_CODE" ;;
  */git/trees/{SHA}) reply "$ROOT_TREE_BODY" "$ROOT_TREE_CODE" ;;
  */git/trees/{GITHUB_TREE}) reply "$GITHUB_TREE_BODY" "$GITHUB_TREE_CODE" ;;
  */git/blobs/*) reply "$BLOB_BODY" "$BLOB_CODE" ;;
  *) reply "" 599 ;;
esac
"""

# 偽の uv。本物の uv run は、CI で .venv を --python 3.12 で作り直し、
# 同じ pytest の中のほかのテストからパッケージが消えてしまう。
# 引数を記録し、UV_* が消えていることを確かめ、今の Python で CLI を起動する。
FAKE_UV = """#!/usr/bin/env bash
echo "uv $*" >> "$TEST_UV_CALLS"
[[ -z "${UV_PROJECT+x}" ]] || { echo 'UV_PROJECT が残っています' >&2; exit 9; }
[[ " $* " == *" python install "* ]] && exit 0
while (($#)) && [[ $1 != dependency-review-exceptions ]]; do shift; done
shift
exec "$TEST_PYTHON" -m reusable_workflows.dependency_review_exceptions "$@"
"""


def ref_body(ref: str, kind: str) -> str:
    """Git refs API の応答。"""
    return json.dumps({"ref": ref, "object": {"type": kind, "sha": SHA}})


def tree(*entries: tuple[str, str, str, str], truncated: bool = False) -> str:
    """Git trees API の応答。entries は (path, mode, type, sha)。"""
    items = [{"path": p, "mode": m, "type": t, "sha": s} for p, m, t, s in entries]
    return json.dumps({"tree": items, "truncated": truncated})


ROOT_WITH_GITHUB = tree(
    ("README.md", "100644", "blob", "e" * 40),
    (".github", "040000", "tree", GITHUB_TREE),
)
GITHUB_WITH_FILE = tree(
    ("workflows", "040000", "tree", "f" * 40),
    ("dependency-review-exceptions.yml", "100644", "blob", BLOB),
)


def action(
    tmp_path: Path, ref: str, **responses: str
) -> subprocess.CompletedProcess[str]:
    """偽の API の応答で fetch.sh を動かす。既定は .github にファイルがある状態。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, script in [("curl", FAKE_CURL), ("uv", FAKE_UV)]:
        path = bin_dir / name
        path.write_text(script)
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "REF": ref,
        "REPOSITORY": "owner/repo",
        "TOKEN": "token",
        "GITHUB_API_URL": "https://api.example",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "CALLS": str(tmp_path / "calls"),
        "TEST_UV_CALLS": str(tmp_path / "uv-calls"),
        "TEST_PYTHON": sys.executable,
        "REF_CODE": "200",
        "REF_BODY": ref_body(ref, "commit"),
        "COMMIT_CODE": "200",
        "COMMIT_BODY": json.dumps({"sha": ref}),
        "ROOT_TREE_CODE": "200",
        "ROOT_TREE_BODY": ROOT_WITH_GITHUB,
        "GITHUB_TREE_CODE": "200",
        "GITHUB_TREE_BODY": GITHUB_WITH_FILE,
        "BLOB_CODE": "200",
        "BLOB_BODY": f"version: 1\nallow-ghsas:\n  - id: {VALID}\n    reason: a\n",
        "UV_PROJECT": "/nonexistent",
        **responses,
    }
    return subprocess.run(
        [
            shutil.which("bash") or "/bin/bash",
            str(ROOT / ".github/actions/dependency-review-exceptions/fetch.sh"),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_reads_file_at_resolved_base_commit(tmp_path: Path) -> None:
    """ブランチを commit に解決し、その commit のツリーを辿ってファイルを読む。"""
    result = action(tmp_path, "refs/heads/main")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text() == f"allow-ghsas={VALID}\n"
    assert (tmp_path / "calls").read_text().splitlines() == [
        f"{API}/git/ref/heads/main",
        f"{API}/git/trees/{SHA}",
        f"{API}/git/trees/{GITHUB_TREE}",
        f"{API}/git/blobs/{BLOB}",
    ]
    # 呼び出し元の uv の設定を読まず、lock のとおり dev を除いて動かす。
    uv_run = (tmp_path / "uv-calls").read_text().splitlines()[-1]
    assert uv_run.startswith("uv --no-config --directory ")
    assert (
        " run --frozen --no-dev --python 3.12 dependency-review-exceptions " in uv_run
    )


def test_branch_names_are_url_encoded(tmp_path: Path) -> None:
    """日本語や / を含むブランチ名も、エンコードして完全一致で解決する。"""
    result = action(tmp_path, "refs/heads/リリース/2026 #1")
    assert result.returncode == 0, result.stdout + result.stderr
    first = (tmp_path / "calls").read_text().splitlines()[0]
    assert first == (
        f"{API}/git/ref/heads/%E3%83%AA%E3%83%AA%E3%83%BC%E3%82%B9%2F2026%20%231"
    )


@pytest.mark.parametrize(
    "responses",
    [
        {"ROOT_TREE_BODY": tree(("README.md", "100644", "blob", "e" * 40))},
        {"GITHUB_TREE_BODY": tree(("workflows", "040000", "tree", "f" * 40))},
    ],
)
def test_missing_file_means_no_exceptions(
    tmp_path: Path, responses: dict[str, str]
) -> None:
    """ツリーに .github かファイルが無いと確かめたときだけ、例外 0 件で通す。"""
    result = action(tmp_path, SHA, **responses)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text() == "allow-ghsas=\n"
    assert "例外はありません" in (tmp_path / "summary").read_text()


NOT_COMMIT = "commit SHA を読めませんでした"


@pytest.mark.parametrize(
    ("ref", "responses", "message"),
    [
        (SHA, {"COMMIT_CODE": "404"}, "commit に解決できませんでした"),
        (SHA, {"COMMIT_BODY": "{}"}, NOT_COMMIT),
        (SHA, {"COMMIT_BODY": json.dumps({"sha": "b" * 40})}, NOT_COMMIT),
        ("refs/heads/main", {"REF_CODE": "404"}, "commit に解決できませんでした"),
        (
            "refs/heads/main",
            {"REF_BODY": ref_body("refs/heads/other", "commit")},
            NOT_COMMIT,
        ),
        (
            "refs/heads/main",
            {"REF_BODY": ref_body("refs/heads/main", "tag")},
            NOT_COMMIT,
        ),
        (SHA, {"ROOT_TREE_CODE": "404"}, "ツリーを読めませんでした（HTTP 404）"),
        (SHA, {"GITHUB_TREE_CODE": "500"}, "ツリーを読めませんでした（HTTP 500）"),
        (SHA, {"ROOT_TREE_BODY": tree(truncated=True)}, "ツリーの形"),
        (SHA, {"ROOT_TREE_BODY": "{}"}, "ツリーの形"),
        (
            SHA,
            {"ROOT_TREE_BODY": tree((".github", "100644", "blob", GITHUB_TREE))},
            "ディレクトリではありません",
        ),
        (
            SHA,
            {
                "GITHUB_TREE_BODY": tree(
                    ("dependency-review-exceptions.yml", "120000", "blob", BLOB)
                )
            },
            "通常のファイルではありません",
        ),
        (
            SHA,
            {
                "GITHUB_TREE_BODY": tree(
                    ("dependency-review-exceptions.yml", "100644", "blob", "")
                )
            },
            "項目を読めませんでした",
        ),
        (SHA, {"BLOB_CODE": "404"}, "HTTP 404"),
        (SHA, {"BLOB_BODY": "version: 1\nwarn-only: true\n"}, "知らない項目"),
        (SHA, {"BLOB_BODY": ""}, "mapping"),
        ("main", {}, "refs/heads"),
        ("refs/tags/v1", {}, "refs/heads"),
        ("refs/pull/1/head", {}, "refs/heads"),
    ],
)
def test_fails_when_exceptions_cannot_be_read(
    tmp_path: Path, ref: str, responses: dict[str, str], message: str
) -> None:
    """読めない・形が違うときは失敗にし、allow-ghsas を出さない。"""
    result = action(tmp_path, ref, **responses)
    assert result.returncode == 1, result.stdout + result.stderr
    assert message in result.stdout + result.stderr
    assert not (tmp_path / "output").exists()
