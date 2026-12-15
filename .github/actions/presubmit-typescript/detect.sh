#!/usr/bin/env bash
# HEAD に tsconfig.json があれば、TypeScript のスタックが入っていると判定する。
# TypeScript は tsconfig.json のあるディレクトリをプロジェクトの根とする
# （https://www.typescriptlang.org/docs/handbook/tsconfig-json.html）。
# PR のコードは実行せず、git が追跡しているファイルの名前だけを読む。
set -euo pipefail
# shellcheck source=SCRIPTDIR/conventions.sh
source "$(dirname "${BASH_SOURCE[0]}")/conventions.sh"
if [[ ! "${BASE:-}" =~ ^[0-9a-f]{40}$ || ! "${HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'presubmit-typescript: BASE と HEAD に40桁のコミット SHA が必要です。' >&2
  exit 2
fi
git cat-file -e "$BASE^{commit}"
git cat-file -e "$HEAD^{commit}"
if [[ -z "$(tracked_configs "$HEAD" "$TSCONFIG")" ]]; then
  echo "stack=false" >> "$GITHUB_OUTPUT"
  echo "changed-tests=false" >> "$GITHUB_OUTPUT"
  echo 'tsconfig.json が無いので、TypeScript の検査は走らせずに成功で終えます。' >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi
echo "stack=true" >> "$GITHUB_OUTPUT"
# integration テストか受け入れテストの設定があり、PR が何かを変えたときだけ、それらのジョブを起動する。
# どのテストを走らせるかは、そのジョブの中で道具が決める。
changed_tests=false
if [[ -n "$(tracked_configs "$HEAD" "($VITEST_INTEGRATION_CONFIG|$VITEST_ACCEPTANCE_CONFIG|$PLAYWRIGHT_CONFIG)")" ]] &&
  ! git diff --quiet --no-renames "$BASE...$HEAD"; then
  changed_tests=true
fi
echo "changed-tests=$changed_tests" >> "$GITHUB_OUTPUT"
if [[ "$changed_tests" == false ]]; then
  echo 'integration テストと受け入れテストの設定が無いか、PR に変更が無いので、それらは走らせません。' >> "$GITHUB_STEP_SUMMARY"
fi
