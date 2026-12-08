"""PR で変えた Terraform root module と lockfile の整合を検査する。"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from reusable_workflows.output import say

LOCKFILE = ".terraform.lock.hcl"
WORK_DIRS = frozenset({".terraform", ".terragrunt-cache"})
IMAGE = (
    "hashicorp/terraform:1.17.1"
    "@sha256:a5d5a5a892c98f60fcbfa81eac2a40fc19e7b3fa7719bccae10ff6111d22524a"
)
INIT_COMMAND = (
    "/bin/terraform",
    "init",
    "-backend=false",
    "-input=false",
    "-lockfile=readonly",
    "-no-color",
)


class UnreadableError(Exception):
    """Terraform のファイルを読めない。"""


def _comment_end(text: str, i: int) -> int:
    """I から始まるコメントの終わりを返す。コメントでなければ i を返す。"""
    if text[i] == "#" or text.startswith("//", i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        if end < 0:
            message = "/* が閉じていません"
            raise UnreadableError(message)
        return end + 2
    return i


def _string_end(text: str, i: int) -> int:
    """文字列の中身を飛ばし、閉じる " の次の位置を返す。${ } の中の文字列も飛ばす。"""
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text.startswith(("$${", "%%{"), i):
            i += 3
        elif text.startswith(("${", "%{"), i):
            i = _template_end(text, i + 2)
        elif text[i] == '"':
            return i + 1
        else:
            i += 1
    message = "文字列が閉じていません"
    raise UnreadableError(message)


def _template_end(text: str, i: int) -> int:
    """${ } の中の式を、文字列とコメントごと飛ばし、閉じる } の次の位置を返す。"""
    depth = 0
    while i < len(text):
        char = text[i]
        if char == '"':
            i = _string_end(text, i + 1)
        elif (end := _comment_end(text, i)) != i:
            i = end
        elif char == "}" and depth == 0:
            return i + 1
        else:
            depth += {"{": 1, "}": -1}.get(char, 0)
            i += 1
    message = "${ が閉じていません"
    raise UnreadableError(message)


HEREDOC = re.compile(r"<<-?([A-Za-z_][\w-]*)[ \t]*\r?\n")
WORD = re.compile(r"[A-Za-z_][\w-]*")


def _heredoc_end(text: str, start: int, name: str) -> int:
    # hclsyntax は <<EOF でも <<-EOF でも、終わりの行の前後の空白を除いて比べる。
    end = re.compile(rf"^[ \t]*{re.escape(name)}[ \t]*\r?$", re.MULTILINE)
    found = end.search(text, start)
    if found is None:
        message = f"heredoc の {name} が閉じていません"
        raise UnreadableError(message)
    return found.end()


def _parts(text: str) -> Iterator[str]:
    """Block の見出しを読むのに要る語、文字列、括弧、改行を、コメントを除いて返す。"""
    i = 0
    while i < len(text):
        char = text[i]
        if (end := _comment_end(text, i)) != i:
            yield from "\n" * text.count("\n", i, end)
            i = end
        elif char == '"':
            i = _string_end(text, i + 1)
            yield '"'
        elif heredoc := HEREDOC.match(text, i):
            i = _heredoc_end(text, heredoc.end(), heredoc[1])
            yield '"'
        elif word := WORD.match(text, i):
            yield word[0]
            i = word.end()
        else:
            if not char.isspace() or char == "\n":
                yield char
            i += 1


CLOSE = {"}": "{", "]": "[", ")": "("}
Heading = tuple[str, ...]


def _blocks(text: str) -> list[tuple[Heading, ...]]:
    """Block ごとに、最上位からその block までの見出しの並びを返す。

    見出しは block の種類と、ラベルの文字列を表す " の並び。provider "aws" なら
    ("provider", '"') になる。
    """
    # 開いている括弧ごとに、括弧と、block の本体ならその見出しを積む。
    stack: list[tuple[str, Heading | None]] = []
    statement: Heading = ()
    paths = []
    for part in _parts(text):
        body = not stack or stack[-1][1] is not None
        if part in {"{", "[", "("}:
            block = part == "{" and body and statement and "=" not in statement
            stack.append((part, statement if block else None))
            if block:
                paths.append(tuple(heading for _, heading in stack if heading))
            statement = ()
        elif part in CLOSE:
            if not stack or stack.pop()[0] != CLOSE[part]:
                message = f"対応しない {part} があります"
                raise UnreadableError(message)
            statement = ()
        elif body:
            statement = () if part == "\n" else (*statement, part)
    if stack:
        message = "block が閉じていません"
        raise UnreadableError(message)
    return paths


def _hcl_root(text: str) -> bool:
    """最上位の terraform block の直下に、backend か cloud の block があるかを返す。"""
    return any(
        len(path) == 2  # noqa: PLR2004
        and path[0][0] == "terraform"
        and path[1][0] in {"backend", "cloud"}
        for path in _blocks(text)
    )


def _json_root(text: str) -> bool:
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as error:
        raise UnreadableError(error) from error
    if not isinstance(doc, dict):
        message = "最上位が object ではありません"
        raise UnreadableError(message)
    blocks = doc.get("terraform")
    return any(
        isinstance(block, dict) and block.get(kind) is not None
        for block in (blocks if isinstance(blocks, list) else [blocks])
        for kind in ("backend", "cloud")
    )


def declares_backend(name: str, source: bytes) -> bool:
    """.tf か .tf.json が、terraform の backend か cloud を書いているかを返す。"""
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UnreadableError(error) from error
    return _json_root(text) if name.endswith(".tf.json") else _hcl_root(text)


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> bytes:
    git = shutil.which("git") or "/usr/bin/git"
    return subprocess.check_output(  # noqa: S603
        [git, *args], cwd=repo, env=env, stderr=subprocess.PIPE
    )


def _terraform_file(name: str) -> bool:
    # Terraform は隠しファイルを構成として読まない。
    return not name.startswith(".") and name.endswith((".tf", ".tf.json"))


def changed_directories(raw: bytes) -> dict[PurePosixPath, bool]:
    """変更したディレクトリと、lockfile を消したかを返す。"""
    fields = raw.rstrip(b"\0").split(b"\0") if raw else []
    directories: dict[PurePosixPath, bool] = {}
    for status, name in zip(fields[::2], fields[1::2], strict=True):
        path = PurePosixPath(os.fsdecode(name))
        if WORK_DIRS.intersection(path.parts):
            continue
        if path.name == LOCKFILE or _terraform_file(path.name):
            deleted = path.name == LOCKFILE and status == b"D"
            directories[path.parent] = directories.get(path.parent, False) or deleted
    return directories


def _is_root(repo: Path, directory: Path) -> bool:
    # 差分に載る移動元のディレクトリが head で symlink に置き換わっていることがある。
    # コンテナの外から、symlink の先にあるホストの Terraform ファイルを読まない。
    if any(path.is_symlink() for path in (*reversed(directory.parents), directory)):
        return False
    if not directory.is_dir():
        return False
    root = False
    for path in directory.iterdir():
        if not _terraform_file(path.name):
            continue
        # Terraform は symlink も読むが、ホスト側では展開した tree の外を読まない。
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            message = f"{path.name!r} のリンク先を開けません"
            raise UnreadableError(message) from error
        if not resolved.is_relative_to(repo):
            message = f"{path.name!r} のリンク先がリポジトリの外にあります"
            raise UnreadableError(message)
        if resolved.is_file():
            root |= declares_backend(path.name, resolved.read_bytes())
        elif path.is_symlink():
            message = f"{path.name!r} のリンク先が通常のファイルではありません"
            raise UnreadableError(message)
    return root


def _init(
    snapshot: Path,
    cache: Path,
    directory: PurePosixPath,
    *,
    timeout: int = 300,
    command: tuple[str, ...] = INIT_COMMAND,
) -> int:
    docker = shutil.which("docker") or "/usr/bin/docker"
    # PR のファイル以外のホストのファイルと認証情報を渡さない。
    # 各 root module に空の Terraform データ用ディレクトリを用意する。
    result = subprocess.run(  # noqa: S603
        [
            docker,
            "run",
            "--rm",
            # Docker の init を PID 1 にし、timeout のシグナルを届ける。
            "--init",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--user={os.getuid() or 65534}:{os.getgid() or 65534}",
            "--tmpfs=/tmp:exec,mode=1777",
            "--entrypoint=/usr/bin/timeout",
            "--env=HOME=/tmp",
            "--env=TF_DATA_DIR=/tmp/terraform",
            "--env=TF_CLI_CONFIG_FILE=/input/terraform.rc",
            "--env=TF_PLUGIN_CACHE_DIR=/provider-cache",
            "--env=TF_CLI_ARGS=",
            "--env=TF_CLI_ARGS_init=",
            "--env=TF_IN_AUTOMATION=1",
            "--env=CHECKPOINT_DISABLE=1",
            "--env=GIT_TERMINAL_PROMPT=0",
            "--env=GIT_SSH_COMMAND=ssh -oBatchMode=yes",
            f"--volume={snapshot}:/input:ro",
            f"--volume={cache}:/provider-cache",
            f"--workdir={PurePosixPath('/input/repo') / directory}",
            IMAGE,
            # Terraform は TERM を受けると通常のエラーと同じ終了コード 1 を返す。
            # 読み取り専用の入力と一時データだけなので、KILL で時間切れを区別する。
            "-s",
            "KILL",
            str(timeout),
            *command,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    for line in result.stdout.splitlines():
        say(f"  terraform: {line}")
    return result.returncode


def _check_directory(
    snapshot: Path, cache: Path, directory: PurePosixPath, *, deleted: bool
) -> bool:
    repo = snapshot / "repo"
    path = repo / directory
    shown = repr(str(directory))
    try:
        if not _is_root(repo, path):
            return True
        lock = path / LOCKFILE
        if deleted or lock.is_symlink() or (lock.exists() and not lock.is_file()):
            say(
                f"{shown}: {LOCKFILE} がありません。"
                "通常のファイルとしてコミットしてください。"
            )
            return False
        say(f"{shown}: terraform init -lockfile=readonly")
        status = _init(snapshot, cache, directory)
        if status == 0:
            return True
    except (OSError, UnreadableError) as error:
        say(f"{shown}: Terraform のファイルか実行環境を開けません: {error!r}")
        return False

    # Docker の終了コードと、BusyBox timeout が送ったシグナルを区別する。
    if status in {125, 126, 127}:
        say(
            f"{shown}: Docker で Terraform を起動できませんでした"
            f"（終了コード {status}）。"
        )
    elif status in {137, 143}:
        say(f"{shown}: Terraform の初期化が時間切れかシグナルで中断されました。")
    else:
        if not lock.is_file():
            say(
                f"{shown}: {LOCKFILE} がありません。"
                "外部 provider を使うなら作成してください。"
            )
        say(
            f"{shown}: 初期化に失敗しました。上の Terraform の診断を確認してください。"
            f"依存関係が変わった場合は手元で terraform init を実行し、"
            f"{LOCKFILE} をコミットしてください。"
        )
    return False


def run(repo: Path, head: str, raw: bytes) -> int:
    """Head のファイルを一時ディレクトリに展開し、PR の作業ツリーは書き換えない。"""
    directories = changed_directories(raw)
    if not directories:
        say("変更した Terraform のファイルはありません。")
        return 0

    with TemporaryDirectory(prefix="terraform-lock-") as temporary:
        work = Path(temporary).resolve()
        snapshot = work / "snapshot"
        snapshot.mkdir(mode=0o755)
        cache = work / "provider-cache"
        cache.mkdir()
        # CLI を root で起動しても、Terraform は非 root で動かす。
        if os.getuid() == 0:
            os.chown(cache, 65534, os.getgid() or 65534)
        (snapshot / "terraform.rc").write_text(
            "provider_installation {\n  direct {}\n}\n", encoding="utf-8"
        )
        # git archive は PR の .gitattributes に従ってファイルを省くことがある。
        # 別の index に head を読み、checkout されるファイルを展開する。
        env = {
            **os.environ,
            "GIT_INDEX_FILE": str(work / "index"),
            "GIT_LFS_SKIP_SMUDGE": "1",
        }
        try:
            _git(repo, "read-tree", head, env=env)
            _git(repo, "checkout-index", "--all", f"--prefix={snapshot}/repo/", env=env)
        except subprocess.CalledProcessError as error:
            say(f"{head}: 検査対象の commit を展開できません: {error.stderr!r}")
            return 1
        failures = sum(
            not _check_directory(
                snapshot, cache, directory, deleted=directories[directory]
            )
            for directory in sorted(directories)
        )
    say(
        f"変更した Terraform のディレクトリ {len(directories)} 件、失敗 {failures} 件。"
    )
    return int(bool(failures))


def main() -> None:
    """コマンドラインの入口。"""
    parser = argparse.ArgumentParser(prog="terraform-lock")
    parser.add_argument("repo", type=Path)
    parser.add_argument("head")
    parser.add_argument("changes", type=Path)
    args = parser.parse_args()
    sys.exit(run(args.repo, args.head, args.changes.read_bytes()))


if __name__ == "__main__":
    main()
