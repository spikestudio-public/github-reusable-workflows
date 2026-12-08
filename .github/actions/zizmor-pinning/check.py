# ruff: noqa: INP001
"""呼び出し元の Git の定義ファイルを、配布側の設定で検査する。"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

AUDITS = {"unpinned-uses", "unpinned-images"}
SHA = re.compile(r"[0-9a-f]{40}")
DISTRIBUTED_WORKFLOW = re.compile(
    r"spikestudio(?:-public)?/github-reusable-workflows/\.github/workflows/[^/@]+\.ya?ml@v[0-9]+"
)
CONFIG = Path(__file__).resolve().with_name("zizmor.yml")
WORKFLOW_DIR = PurePosixPath(".github/workflows")
JOB_USES_ROUTE_LENGTH = 3


def git(*args: str) -> bytes:
    """Git の結果を、ファイル名や blob を変換せずに取り出す。"""
    return subprocess.check_output([shutil.which("git") or "/usr/bin/git", *args])  # noqa: S603


def definitions(base: str, head: str) -> Iterator[tuple[Path, str]]:
    """対象の定義ファイルと blob ID を head の tree から取り出す。"""
    changed = None
    if base:
        names = git(
            "diff", "--name-only", "--no-renames", "-z", f"{base}...{head}", "--"
        )
        changed = set(names.split(b"\0"))
    for entry in git("ls-tree", "-r", "-z", f"{head}^{{commit}}").split(b"\0"):
        if not entry:
            continue
        metadata, filename = entry.split(b"\t", 1)
        if changed is not None and filename not in changed:
            continue
        path = PurePosixPath(os.fsdecode(filename))
        workflow = path.parent == WORKFLOW_DIR and path.suffix in {".yml", ".yaml"}
        if not workflow and path.name not in {"action.yml", "action.yaml"}:
            continue
        mode, _, oid = metadata.split()
        if mode not in {b"100644", b"100755"}:
            message = (
                f"{path!r}: workflow と action の定義は通常のファイルにしてください。"
            )
            raise ValueError(message)
        yield Path(path), oid.decode("ascii")


def audit(base: str, head: str, zizmor: str) -> list:
    """呼び出し元の設定・ignore・lockfile を混ぜず、定義だけを zizmor に渡す。"""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        targets = list(definitions(base, head))
        if not targets:
            return []
        for path, oid in targets:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git("cat-file", "blob", oid))
        return json.loads(
            subprocess.check_output(  # noqa: S603 — zizmor は action のセットアップで取得済み
                [
                    zizmor,
                    "--offline",
                    "--config",
                    str(CONFIG),
                    "--no-ignores",
                    "--persona=pedantic",
                    "--strict-collection",
                    "--collect=all",
                    "--no-exit-codes",
                    "--format=json-v1",
                    ".",
                ],
                cwd=root,
            )
        )


def violations(findings: list) -> Iterator[tuple[str, int, int, str, str]]:
    """対象 audit の主位置と参照を返し、配布 workflow の vN だけを除く。"""
    for finding in findings:
        ident = finding["ident"]
        if ident not in AUDITS:
            continue
        for location in finding["locations"]:
            symbolic = location["symbolic"]
            if symbolic["kind"] != "Primary":
                continue
            concrete = location["concrete"]
            feature_kind = symbolic["feature_kind"]
            reference = concrete["feature"].strip()
            if ident == "unpinned-uses" and isinstance(feature_kind, dict):
                reference = feature_kind["Subfeature"]["fragment"]["Raw"]
                route = symbolic["route"]["route"]
                if (
                    len(route) == JOB_USES_ROUTE_LENGTH
                    and route[0] == {"Key": "jobs"}
                    and route[-1] == {"Key": "uses"}
                    and DISTRIBUTED_WORKFLOW.fullmatch(reference)
                ):
                    continue
            path = symbolic["key"]["Local"]["verbatim_path"].removeprefix("./")
            point = concrete["location"]["start_point"]
            yield path, point["row"] + 1, point["column"] + 1, ident, reference


def command_text(text: str) -> str:
    """GitHub Actions の workflow command のメッセージをエスケープする。"""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main() -> int:
    """検査結果を annotation と job summary に出し、指摘があれば失敗する。"""
    base, head = os.environ.get("BASE", ""), os.environ.get("HEAD", "")
    if not SHA.fullmatch(head) or (base and not SHA.fullmatch(base)):
        message = "HEAD と、省略しない場合は BASE に 40 桁のコミット SHA が必要です。"
        raise ValueError(message)
    findings = list(violations(audit(base, head, sys.argv[1])))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(f"## zizmor pinning\n\n違反 {len(findings)} 件\n")
        if findings:
            summary.write("\n<pre>\n")
            for path, line, column, ident, reference in findings:
                file_property = (
                    command_text(path).replace(":", "%3A").replace(",", "%2C")
                )
                message = f"{ident}: {reference}"
                sys.stdout.write(
                    f"::error file={file_property},line={line},col={column}"
                    f"::{command_text(message)}\n"
                )
                summary.write(
                    f"{html.escape(path)}:{line}:{column}: {html.escape(message)}\n"
                )
            summary.write("</pre>\n")
    return int(bool(findings))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"zizmor pinning: {error}")
