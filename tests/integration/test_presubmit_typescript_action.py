"""presubmit-typescript の action のシェルを、実際の git 履歴で動かす。

道具（tsc・ESLint・Vitest など）は、呼ばれた場所と引数を書き出す偽の npx に差し替える。
規約の場所の設定ファイルから、どの道具を、どこで、何に対して呼ぶかを確かめる。
"""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / ".github/actions/presubmit-typescript"
WORKFLOW = ROOT / ".github/workflows/required-presubmit.yml"
# 呼ばれた場所（作業ツリーからの相対）と引数を 1 回 1 行で書き出す偽の npx。
# vitest list と playwright --list には、listed に書いたファイルのうち、
# 呼ばれた場所の下にあるものを返す。
# FAIL_IN に書いた場所で呼ばれたら失敗する。
FAKE_NPX = """\
#!/usr/bin/env bash
shift  # --no-install
here=$(pwd -P); here=${here#"$REPO"}; here=${here#/}
printf '%s|%s\\n' "${here:-.}" "$*" >> "$REPO/../calls"
if [[ "$1 $2" == "vitest list" ]]; then
  for arg in "$@"; do
    if [[ "$arg" == --json=* ]]; then
      grep -F "$(pwd -P)/" "$REPO/../listed" | jq -R '{file: .}' | jq -s . \\
        > "${arg#--json=}"
    fi
  done
elif [[ "$*" == *--list* ]]; then
  grep -F "$(pwd -P)/" "$REPO/../listed" | jq -R . | jq -s --arg root "$(pwd -P)" \\
    '{config: {rootDir: $root}, suites: map({file: ltrimstr($root + "/")})}' \\
    > "$PLAYWRIGHT_JSON_OUTPUT_NAME"
fi
! grep -qxF "${here:-.}" "$REPO/../fail-in" 2>/dev/null
"""


def git(root: Path, *args: str) -> str:
    """試験用の一時リポジトリを操作する。"""
    return subprocess.run(
        [shutil.which("git") or "/usr/bin/git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def commit(root: Path, message: str) -> str:
    """試験のファイル変更をコミットする。"""
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def write(root: Path, *paths: str) -> None:
    """空のファイルを、ディレクトリごと作る。"""
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("\n")


def repository(tmp_path: Path) -> Path:
    """試験用の一時リポジトリと、偽の npx を置いた PATH を作る。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npx = bin_dir / "npx"
    npx.write_text(FAKE_NPX)
    npx.chmod(npx.stat().st_mode | stat.S_IEXEC)
    return repo


def script(
    repo: Path, name: str, base: str, head: str, *args: str
) -> subprocess.CompletedProcess[str]:
    """Action のシェルを、偽の npx で実行する。"""
    tmp = repo.parent
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(ACTION / name), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PATH": f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "REPO": str(repo.resolve()),
            "BASE": base,
            "HEAD": head,
            "PACKAGE_MANAGER": "npm",
            "GITHUB_OUTPUT": str(tmp / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp / "summary"),
        },
    )


def calls(repo: Path) -> list[str]:
    """偽の npx が受けた呼び出し。"""
    path = repo.parent / "calls"
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        # 入れ子の tsconfig.json でも TypeScript と判定する。
        # 判定を誤ると、検査を飛ばしたまま通る。
        (["pkg/tsconfig.json"], "stack=true\nchanged-tests=false\n"),
        ([], "stack=false\nchanged-tests=false\n"),
        # integration テストの設定があれば、どのファイルの変更でも、
        # 関わるテストを道具に選ばせるジョブを起動する。
        (
            ["tsconfig.json", "pkg/vitest.integration.config.ts"],
            "stack=true\nchanged-tests=true\n",
        ),
    ],
)
def test_detect_decides_stack_and_changed_tests_job(
    tmp_path: Path, files: list[str], expected: str
) -> None:
    """スタックの判別と、integration・受け入れテストのジョブを起動するかを決める。"""
    repo = repository(tmp_path)
    write(repo, *files)
    base = commit(repo, "base")
    write(repo, "src/changed.ts")
    head = commit(repo, "head")
    result = script(repo, "detect.sh", base, head)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "output").read_text() == expected


def test_static_runs_each_tool_once_per_config_and_reports_every_failure(
    tmp_path: Path,
) -> None:
    """型検査は tsconfig.json ごと、lint と整形は一番上の設定ごとに 1 回走らせる。

    ESLint と Prettier はファイルごとに近い設定を探すので、
    下の設定で重ねて走らせると時間が倍になる。
    1 つが落ちても残りを走らせ、全部の失敗を 1 回の実行で返す。
    """
    repo = repository(tmp_path)
    write(
        repo,
        "tsconfig.json",
        "packages/a/tsconfig.json",
        "packages/a/tsconfig.build.json",
        "eslint.config.ts",
        "packages/a/eslint.config.mjs",
        "packages/a/.prettierrc.json",
        "packages/b/prettier.config.js",
    )
    head = commit(repo, "head")
    (tmp_path / "fail-in").write_text("packages/a\n")
    result = script(repo, "run.sh", head, head, "static")
    assert result.returncode == 1, result.stdout + result.stderr
    assert calls(repo) == [
        ".|tsc --noEmit -p tsconfig.json",
        "packages/a|tsc --noEmit -p tsconfig.json",
        ".|eslint . --max-warnings 0",
        "packages/a|prettier --check .",
        "packages/b|prettier --check .",
    ]
    assert "型検査（packages/a）" in result.stdout
    assert "整形の確認（packages/a）" in result.stdout


def test_unit_runs_every_vitest_config(tmp_path: Path) -> None:
    """Vitest.config.* ごとに unit テストの全件を走らせる。

    層の名前の付いた設定（vitest.integration.config.* など）は使わない。
    """
    repo = repository(tmp_path)
    write(
        repo,
        "tsconfig.json",
        "vitest.config.ts",
        "packages/a/vitest.config.mts",
        "packages/a/vitest.integration.config.ts",
    )
    head = commit(repo, "head")
    result = script(repo, "run.sh", head, head, "unit")
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls(repo) == [".|vitest run", "packages/a|vitest run"]


def test_changed_selects_related_integration_and_changed_acceptance_tests(
    tmp_path: Path,
) -> None:
    """Integration は related で選び、受け入れテストは変えたファイル自身だけを走らせる。

    integration は、変えたファイルを Vitest の related に渡す。

    消したファイルも related に渡す。渡さないと、実装を消してテストが壊れた PR で、
    そのテストが選ばれない（#78）。
    """
    repo = repository(tmp_path)
    write(
        repo,
        "tsconfig.json",
        "src/gone.ts",
        "pkg/vitest.integration.config.ts",
        "pkg/vitest.acceptance.config.ts",
        "pkg/tests/acceptance/old.test.ts",
        "e2e/playwright.config.ts",
        "e2e/old.spec.ts",
    )
    base = commit(repo, "base")
    (repo / "src/gone.ts").unlink()
    write(repo, "src/new.ts", "pkg/tests/acceptance/new.test.ts", "e2e/a+b.spec.ts")
    head = commit(repo, "head")
    root = repo.resolve()
    (tmp_path / "listed").write_text(
        "\n".join(
            str(root / path)
            for path in [
                "pkg/tests/acceptance/old.test.ts",
                "pkg/tests/acceptance/new.test.ts",
                "e2e/old.spec.ts",
                "e2e/a+b.spec.ts",
            ]
        )
        + "\n"
    )
    result = script(repo, "run.sh", base, head, "changed")
    assert result.returncode == 0, result.stdout + result.stderr
    changed = " ".join(
        str(root / path)
        for path in [
            "e2e/a+b.spec.ts",
            "pkg/tests/acceptance/new.test.ts",
            "src/gone.ts",
            "src/new.ts",
        ]
    )
    assert [call for call in calls(repo) if "list" not in call] == [
        (
            "pkg|vitest related --run --passWithNoTests "
            f"--config vitest.integration.config.ts {changed}"
        ),
        (
            "pkg|vitest run --config vitest.acceptance.config.ts "
            "tests/acceptance/new.test.ts"
        ),
        "e2e|playwright install --with-deps",
        r"e2e|playwright test --config playwright.config.ts a\+b\.spec\.ts$",
    ]


def test_missing_or_invalid_inputs_explain_failure(tmp_path: Path) -> None:
    """SHA か区分が無いときは、道具を呼ばずに理由を出して止まる。"""
    repo = repository(tmp_path)
    head = commit(repo, "head")
    assert "40桁のコミット SHA" in script(repo, "run.sh", "", head, "unit").stderr
    result = script(repo, "run.sh", head, head, "everything")
    assert result.returncode != 0
    assert "知らない区分" in result.stderr
    assert calls(repo) == []


def required_check() -> tuple[dict, dict]:
    """presubmit-required のジョブと、全ジョブを読む。"""
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return jobs["presubmit-required"], jobs


def test_required_check_waits_for_every_job() -> None:
    """必須チェックが、すべての検査のジョブの結果を、期待する結果と比べる。

    検査のジョブを足して needs か EXPECTED に足し忘れると、そのジョブが落ちても
    必須チェックが通る（#76）。
    """
    required, jobs = required_check()
    assert required["if"] == "always()"
    assert set(required["needs"]) == set(jobs) - {"presubmit-required"}
    expected = required["steps"][0]["env"]["EXPECTED"]
    for job in required["needs"]:
        assert f'"{job}":' in expected


@pytest.mark.parametrize(
    ("result", "expected", "passes"),
    [
        ("success", "success", True),
        # スタックが無いと判定して起動しなかったジョブだけを、成功と数える。
        ("skipped", "skipped", True),
        # detect が失敗して検査が飛ばされたときは、成功にしない。
        ("skipped", "", False),
        ("cancelled", "success", False),
    ],
)
def test_required_check_counts_skipped_only_when_expected(
    tmp_path: Path, result: str, expected: str, *, passes: bool
) -> None:
    """必須チェックの判定のシェルを、ジョブの結果と期待を与えて動かす。"""
    required, _ = required_check()
    run = subprocess.run(
        [shutil.which("bash") or "/bin/bash", "-c", required["steps"][0]["run"]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "RESULTS": json.dumps({"typescript-all": {"result": result}}),
            "EXPECTED": json.dumps({"typescript-all": expected}),
        },
    )
    assert (run.returncode == 0) is passes, run.stdout + run.stderr
