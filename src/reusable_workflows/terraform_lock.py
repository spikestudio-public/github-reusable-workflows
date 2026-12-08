"""PR で足した init -upgrade と、lockfile の無い root module の変更を止める。"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from reusable_workflows.output import say

LOCKFILE = ".terraform.lock.hcl"
REGULAR = ("100644", "100755")
TOOLS = frozenset({"terraform", "tofu", "terragrunt"})
# 引数を文字列として出すだけのコマンド。init -upgrade をしないよう案内する文を通す。
PRINTERS = frozenset({"echo", "printf"})
# Terraform と Terragrunt が作る作業用のディレクトリ。誤ってコミットされても読まない。
WORK_DIRS = frozenset({".terraform", ".terragrunt-cache"})
CLI_ARGS = frozenset({"TF_CLI_ARGS", "TF_CLI_ARGS_init"})
# Go の flag が false と読む値。-upgrade=false は upgrade しない。
FALSE = frozenset({"0", "f", "F", "false", "FALSE", "False"})


class UnreadableError(Exception):
    """検査に使うファイルを読めない。"""


@dataclass(frozen=True)
class Change:
    """git diff --raw の 1 件。消したファイルの new_mode は 000000 になる。

    名前を変えたファイルは、old_path が比較元のパスを持つ。それ以外は path と同じ。
    """

    old_mode: str
    new_mode: str
    old_blob: str
    new_blob: str
    old_path: str
    path: str


@dataclass(frozen=True)
class Finding:
    """init -upgrade を書いた場所。text で比較元の同じコマンドと突き合わせる。"""

    path: str
    text: str


def upgrade_flag(word: str) -> bool:
    """-upgrade と、false でない値を付けた -upgrade= を見分ける。"""
    name, sep, value = word.lstrip("-").partition("=")
    return word.startswith("-") and name == "upgrade" and not (sep and value in FALSE)


def _upgrade_args(value: str) -> bool:
    try:
        return any(upgrade_flag(word) for word in shlex.split(value))
    except ValueError:
        # 引用符の閉じていない値は、Terraform に渡る前にシェルが失敗する。
        return False


SHELLS = frozenset({"sh", "bash", "dash", "ksh", "zsh"})
# コマンドの名前の前に置ける予約語。echo で始まるコマンドかを見るときに飛ばす。
KEYWORDS = frozenset(
    {"!", "{", "do", "elif", "else", "if", "then", "time", "until", "while"}
)
REDIRECT = re.compile(r"[0-9]*(?:<<<|<<-|<<|>>|>&|<&|>\||<>|>|<)")
OPERATORS = "\n;&|()"


@dataclass
class _Command:
    """単純なコマンド 1 つ。bodies は heredoc と <<< で渡す標準入力を持つ。"""

    words: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    bodies: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Heredoc:
    delimiter: str
    strip_tabs: bool
    expand: bool
    owner: _Command


class _Lexer:
    """シェルの文法のうち、どの文字列がコマンドとして動くかを決める部分だけを読む。

    引用符、行の継続、コメント、heredoc、$( ) と ` ` を扱う。
    変数の中身や eval は読まない。
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        self.commands: list[_Command] = []

    def run(self) -> list[_Command]:
        """スクリプト全体を読み、$( ) の中も含めたコマンドを返す。"""
        self._script(nested=False)
        return self.commands

    def expansions(self) -> list[_Command]:
        """Heredoc の中身のように、$( ) と ` ` だけが動く文字列を読む。"""
        self._quoted(closing="")
        return self.commands

    def _new(self) -> _Command:
        command = _Command()
        self.commands.append(command)
        return command

    def _blanks(self) -> None:
        while self.i < len(self.text):
            if self.text[self.i] in " \t":
                self.i += 1
            elif self.text.startswith("\\\n", self.i):
                self.i += 2
            else:
                return

    def _script(self, *, nested: bool) -> None:
        """コマンドを読む。nested なら、$( に対応する ) の次で止まる。"""
        command = self._new()
        heredocs: list[_Heredoc] = []
        depth = 0
        while True:
            self._blanks()
            if self.i >= len(self.text):
                return
            char = self.text[self.i]
            if redirect := REDIRECT.match(self.text, self.i):
                self.i = redirect.end()
                self._redirect(redirect[0].lstrip("0123456789"), command, heredocs)
            elif char == "#":
                # コメントは改行で終わる。末尾の \\ で次の行へは続かない。
                end = self.text.find("\n", self.i)
                self.i = len(self.text) if end < 0 else end
            elif char in OPERATORS:
                self.i += 1
                command = self._new()
                if char == "\n":
                    self._bodies(heredocs)
                    heredocs = []
                depth += {"(": 1, ")": -1}.get(char, 0)
                if depth < 0 and nested:
                    return
                depth = max(depth, 0)
            else:
                command.words.append(self._word()[0])

    def _redirect(self, op: str, command: _Command, heredocs: list[_Heredoc]) -> None:
        self._blanks()
        target, quoted = self._word()
        if op in {"<<", "<<-"}:
            heredocs.append(_Heredoc(target, op == "<<-", not quoted, command))
        elif op == "<<<":
            command.bodies.append(target)
        else:
            command.targets.append(target)

    def _bodies(self, heredocs: list[_Heredoc]) -> None:
        """改行の後に続く heredoc の中身を、区切りの行まで読む。"""
        for heredoc in heredocs:
            lines = []
            while self.i < len(self.text):
                end = self.text.find("\n", self.i)
                end = len(self.text) if end < 0 else end
                line = self.text[self.i : end]
                self.i = end + 1
                if heredoc.strip_tabs:
                    line = line.lstrip("\t")
                if line == heredoc.delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            heredoc.owner.bodies.append(body)
            if heredoc.expand:
                self.commands += _Lexer(body).expansions()

    def _word(self) -> tuple[str, bool]:
        """引用符を外した単語と、引用符かバックスラッシュを含んでいたかを返す。"""
        parts = []
        quoted = False
        text = self.text
        while self.i < len(text) and text[self.i] not in " \t<>" + OPERATORS:
            char = text[self.i]
            if char == "\\":
                quoted = True
                parts.append(text[self.i + 1 : self.i + 2].replace("\n", ""))
                self.i += 2
            elif char == "'" or text.startswith("$'", self.i):
                quoted = True
                parts.append(self._single(ansi=char == "$"))
            elif char == '"':
                quoted = True
                self.i += 1
                parts.append(self._quoted(closing='"'))
            else:
                parts.append(self._expansion())
        return "".join(parts), quoted

    def _single(self, *, ansi: bool) -> str:
        """'...' と $'...' の中身を返す。$'...' だけがバックスラッシュで ' を書ける。"""
        self.i += 2 if ansi else 1
        start = self.i
        while self.i < len(self.text) and self.text[self.i] != "'":
            self.i += 2 if ansi and self.text[self.i] == "\\" else 1
        self.i += 1
        return self.text[start : self.i - 1]

    def _quoted(self, closing: str) -> str:
        """二重引用符の中身を返す。closing が空なら最後まで読む。"""
        parts = []
        text = self.text
        while self.i < len(text):
            char = text[self.i]
            if closing and char == closing:
                self.i += 1
                break
            if char == "\\" and text[self.i + 1 : self.i + 2] in {
                "$",
                "`",
                '"',
                "\\",
                "\n",
            }:
                parts.append(text[self.i + 1].replace("\n", ""))
                self.i += 2
            else:
                parts.append(self._expansion())
        return "".join(parts)

    def _expansion(self) -> str:
        """$( ) と ` ` の中のコマンドを読んで元の文字列を返す。他は 1 文字進む。"""
        text = self.text
        start = self.i
        if text.startswith("$(", start):
            self.i += 2
            self._script(nested=True)
        elif text[start] == "`":
            self.i += 1
            while self.i < len(text) and text[self.i] != "`":
                self.i += 2 if text[self.i] == "\\" else 1
            self.i += 1
            inner = re.sub(r"\\([$`\\])", r"\1", text[start + 1 : self.i - 1])
            self.commands += _Lexer(inner).run()
        elif text.startswith("${", start):
            self.i += 2
            depth = 1
            while self.i < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[self.i], 0)
                self.i += 1
        else:
            self.i += 1
        return text[start : self.i]


def _cli_args(word: str) -> bool:
    """TF_CLI_ARGS か TF_CLI_ARGS_init に -upgrade を代入するか足すかを返す。"""
    name, sep, value = word.partition("=")
    return bool(sep) and name.removesuffix("+") in CLI_ARGS and _upgrade_args(value)


def _shell_scripts(args: list[str], stdin: list[str]) -> list[str]:
    """Sh や bash が動かすスクリプトを返す。

    -c の文字列か、スクリプトのファイルを渡さないときの標準入力を返す。
    """
    words = iter(args)
    inline = False
    for word in words:
        if word in {"-o", "+o"}:
            next(words, None)
        elif word.startswith(("-", "+")) and word != "--":
            short = word.startswith("-") and not word.startswith("--")
            inline = inline or (short and "c" in word[1:])
        else:
            operand = next(words, "") if word == "--" else word
            return [operand] if inline else []
    return [] if inline else stdin


def _tool_upgrade(words: list[str]) -> Iterator[str]:
    for start, word in enumerate(words):
        if PurePosixPath(word).name in TOOLS:
            rest = words[start + 1 :]
            if "init" in rest and any(
                map(upgrade_flag, rest[rest.index("init") + 1 :])
            ):
                yield " ".join(words[start:])
            return


def _upgrade_command(command: _Command) -> Iterator[str]:
    words = command.words
    start = next(
        (i for i, word in enumerate(words) if "=" not in word and word not in KEYWORDS),
        len(words),
    )
    program = PurePosixPath(words[start]).name if start < len(words) else ""
    # GITHUB_ENV に書いた代入は、後のステップの環境変数になる。
    to_env = any("GITHUB_ENV" in target for target in command.targets)
    lines = [line for body in command.bodies for line in body.splitlines()]
    if to_env or program not in PRINTERS:
        yield from filter(_cli_args, [*words, *lines] if to_env else words)
    if program in PRINTERS:
        return
    if program in SHELLS:
        for script in _shell_scripts(words[start + 1 :], command.bodies):
            yield from upgrade_inits(script)
    yield from _tool_upgrade(words)


def upgrade_inits(script: str) -> Iterator[str]:
    """シェルのスクリプトから、provider を lockfile の外へ上げるコマンドを返す。"""
    for command in _Lexer(script.replace("\r\n", "\n")).run():
        yield from _upgrade_command(command)


def _env_upgrades(env: object) -> Iterator[str]:
    for name, value in _dict(env).items():
        if name in CLI_ARGS and isinstance(value, str) and _upgrade_args(value):
            yield f"{name}={value}"


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _dict(value: object) -> dict[object, object]:
    return value if isinstance(value, dict) else {}


def _yaml(source: bytes) -> dict[object, object]:
    try:
        return _dict(yaml.safe_load(source))
    except yaml.YAMLError as error:
        raise UnreadableError(error) from error


def _steps(steps: object) -> Iterator[str]:
    for step in map(_dict, _list(steps)):
        yield from _env_upgrades(step.get("env"))
        run = step.get("run")
        if isinstance(run, str):
            yield from upgrade_inits(run)


def workflow(source: bytes) -> Iterator[str]:
    """Workflow の run と、workflow、ジョブ、コンテナ、ステップの env を読む。"""
    doc = _yaml(source)
    yield from _env_upgrades(doc.get("env"))
    for job in map(_dict, _dict(doc.get("jobs")).values()):
        yield from _env_upgrades(job.get("env"))
        yield from _env_upgrades(_dict(job.get("container")).get("env"))
        yield from _steps(job.get("steps"))


def action(source: bytes) -> Iterator[str]:
    """Composite action のステップの run と env を読む。"""
    yield from _steps(_dict(_yaml(source).get("runs")).get("steps"))


def _task(task: object) -> Iterator[str]:
    if isinstance(task, str):
        yield from upgrade_inits(task)
        return
    task_map = {"cmds": task} if isinstance(task, list) else _dict(task)
    yield from _env_upgrades(task_map.get("env"))
    scripts = [task_map.get("cmd")]
    for command in _list(task_map.get("cmds")):
        item = _dict(command)
        scripts += [command, item.get("cmd"), item.get("defer")]
    for precondition in _list(task_map.get("preconditions")):
        scripts.append(_dict(precondition).get("sh", precondition))
    for script in scripts:
        if isinstance(script, str):
            yield from upgrade_inits(script)


def taskfile(source: bytes) -> Iterator[str]:
    """Task の env と、各 task の env、cmd、cmds、defer、preconditions を読む。"""
    doc = _yaml(source)
    yield from _env_upgrades(doc.get("env"))
    for task in _dict(doc.get("tasks")).values():
        yield from _task(task)


def mise(source: bytes) -> Iterator[str]:
    """Mise の設定ファイルの env と、各 task の env と run を読む。"""
    try:
        doc = tomllib.loads(source.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise UnreadableError(error) from error
    yield from _env_upgrades(doc.get("env"))
    for task in _dict(doc.get("tasks")).values():
        task_map = {"run": task} if isinstance(task, str | list) else _dict(task)
        yield from _env_upgrades(task_map.get("env"))
        run = task_map.get("run")
        for script in [run] if isinstance(run, str) else _list(run):
            if isinstance(script, str):
                yield from upgrade_inits(script)


def shell(source: bytes) -> Iterator[str]:
    """シェルスクリプトと mise の file task を読む。"""
    # 探すコマンドは ASCII なので、読めないバイトを置き換えても見落とさない。
    yield from upgrade_inits(source.decode(errors="replace"))


Reader = Callable[[bytes], Iterator[str]]
TASKFILES = frozenset(
    {"Taskfile.yml", "Taskfile.yaml", "taskfile.yml", "taskfile.yaml"}
)
MISE_CONFIGS = (
    ("mise.toml",),
    (".mise.toml",),
    (".mise", "config.toml"),
    ("mise", "config.toml"),
    (".config", "mise.toml"),
    (".config", "mise", "config.toml"),
)
MISE_TASK_DIRS = (
    (".mise", "tasks"),
    ("mise", "tasks"),
    (".config", "mise", "tasks"),
    ("mise-tasks",),
    (".mise-tasks",),
)


def terraform_file(path: str) -> bool:
    """変えると、そのディレクトリの root module を確かめるファイルかを返す。"""
    name = PurePosixPath(path).name
    return name.endswith((".tf", ".tf.json")) or name == LOCKFILE


def reader(path: str) -> Reader:
    """check.sh が渡したパスを、コマンドを読む形式に振り分ける。"""
    *directories, name = PurePosixPath(path).parts
    if directories == [".github", "workflows"] and name.endswith((".yml", ".yaml")):
        return workflow
    if name in {"action.yml", "action.yaml"}:
        return action
    if name in TASKFILES:
        return taskfile
    if any(tuple([*directories, name][-len(tail) :]) == tail for tail in MISE_CONFIGS):
        return mise
    in_task_dir = any(
        tuple(directories[i : i + len(task_dir)]) == task_dir
        for task_dir in MISE_TASK_DIRS
        for i in range(len(directories))
    )
    if name.endswith((".sh", ".bash")) or in_task_dir:
        return shell
    message = f"{path}: check.sh が渡す形式ではありません"
    raise ValueError(message)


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
        _dict(block).get(kind) is not None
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


class Git:
    """検査対象の commit の blob と tree だけを読み、作業ツリーを開かない。"""

    def __init__(self, repo: Path) -> None:
        """Git の実行ファイルを絶対パスで見つける。"""
        self.repo = repo
        self.git = shutil.which("git") or "/usr/bin/git"

    def _run(self, *args: str) -> bytes:
        return subprocess.check_output([self.git, *args], cwd=self.repo)  # noqa: S603

    def blob(self, oid: str) -> bytes:
        """Blob の中身をそのまま返す。"""
        return self._run("cat-file", "blob", oid)

    def entries(self, commit: str, directory: str) -> dict[str, tuple[str, str]]:
        """ディレクトリの直下の名前ごとに mode と blob を返す。無いディレクトリは空。"""
        spec = [f"{directory}/"] if directory else []
        listing = self._run("ls-tree", "-z", "--full-tree", commit, "--", *spec)
        result = {}
        for entry in filter(None, listing.split(b"\0")):
            meta, _, path = entry.partition(b"\t")
            mode, _, oid = meta.decode().split(" ")
            result[PurePosixPath(os.fsdecode(path)).name] = (mode, oid)
        return result


def locks_providers(source: bytes) -> bool:
    """Lockfile が、最上位の provider block で 1 つ以上の版を固定しているかを返す。"""
    try:
        return (("provider", '"'),) in _blocks(source.decode("utf-8-sig"))
    except (UnicodeDecodeError, UnreadableError):
        return False


def missing_lockfile(git: Git, head: str, directory: str) -> bool:
    """Head の backend か cloud を書いた root module に、使える lockfile が無いか。"""
    entries = git.entries(head, directory)
    mode, oid = entries.get(LOCKFILE, ("", ""))
    if mode in REGULAR and locks_providers(git.blob(oid)):
        return False
    return any(
        mode in REGULAR
        and name.endswith((".tf", ".tf.json"))
        and declares_backend(name, git.blob(oid))
        for name, (mode, oid) in entries.items()
    )


def parse_changes(raw: bytes) -> list[Change]:
    """-M の git diff --raw -z を読む。名前を変えた R の行は、前後のパスを持つ。"""
    fields = raw.rstrip(b"\0").split(b"\0") if raw else []
    changes = []
    i = 0
    while i < len(fields):
        old_mode, new_mode, old_blob, new_blob, status = fields[i][1:].decode().split()
        count = 2 if status.startswith("R") else 1
        paths = [os.fsdecode(path) for path in fields[i + 1 : i + 1 + count]]
        changes.append(
            Change(old_mode, new_mode, old_blob, new_blob, paths[0], paths[-1])
        )
        i += 1 + count
    return changes


def _findings(git: Git, mode: str, oid: str, path: str, *, head: bool) -> list[Finding]:
    if mode not in REGULAR:
        return []
    read = reader(path)
    try:
        return [Finding(path, text) for text in read(git.blob(oid))]
    except UnreadableError as error:
        # 構文を読めない設定ファイルは、GitHub も Task も mise も読めず、
        # コマンドを動かさない。比較元で読めなければ、head の init -upgrade を
        # すべて新しいとみなす。
        if head:
            first = str(error).splitlines()[0]
            say(f"{path}: 構文を読めないので、コマンドの無いファイルとみなします")
            say(f"  {first}")
        return []


def added_upgrades(git: Git, changes: list[Change]) -> list[Finding]:
    """ファイルごとに、head の init -upgrade から比較元にある同じコマンドを数だけ除く。

    名前を変えたファイルは、変える前のファイルと比べる。別のファイルへ移した
    init -upgrade は、移した先のファイルで新しく足したものとみなす。
    """
    added = []
    for change in changes:
        if terraform_file(change.path):
            continue
        before = Counter(
            finding.text
            for finding in _findings(
                git, change.old_mode, change.old_blob, change.old_path, head=False
            )
            if not terraform_file(change.old_path)
        )
        for finding in _findings(
            git, change.new_mode, change.new_blob, change.path, head=True
        ):
            if before[finding.text]:
                before[finding.text] -= 1
            else:
                added.append(finding)
    return added


def _changed_directories(changes: list[Change]) -> list[str]:
    directories = {
        str(PurePosixPath(path).parent)
        for change in changes
        for path in {change.old_path, change.path}
        if terraform_file(path)
    }
    return sorted(
        "" if directory == "." else directory
        for directory in directories
        if not WORK_DIRS & set(PurePosixPath(directory).parts)
    )


def lockfile_failures(git: Git, head: str, changes: list[Change]) -> int:
    """変えたディレクトリのうち、lockfile の無い root module と読めないものを数える。"""
    failures = 0
    for directory in _changed_directories(changes):
        shown = directory or "リポジトリの直下"
        try:
            missing = missing_lockfile(git, head, directory)
        except UnreadableError as error:
            say(f"{shown}: Terraform のファイルを読めません: {error}", error=True)
            failures += 1
            continue
        if missing:
            say(
                f"{shown}: backend か cloud を書いた root module を変えていますが、"
                f"{LOCKFILE} が無いか、provider の版を固定していません。"
                f"terraform init で作った {LOCKFILE} をコミットしてください。"
            )
            failures += 1
    return failures


def run(repo: Path, head: str, raw: bytes) -> int:
    """検査して、違反か読めない Terraform のファイルがあれば 1 を返す。"""
    git = Git(repo)
    changes = parse_changes(raw)
    upgrades = added_upgrades(git, changes)
    for finding in upgrades:
        say(
            f"{finding.path}: init -upgrade を足しています（{finding.text}）。"
            "-upgrade を外してください。provider の版を上げるときは、手元で "
            f"init -upgrade を実行し、{LOCKFILE} の変更を PR に入れてください。"
        )
    failures = len(upgrades) + lockfile_failures(git, head, changes)
    say(f"変更したファイル {len(changes)} 件を検査しました。違反 {failures} 件。")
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
