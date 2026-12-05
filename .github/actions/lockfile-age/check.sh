#!/usr/bin/env bash
# PR のコードや設定は実行しない。git の blob だけを一時ファイルへ取り出す。
set -euo pipefail
if [[ ! "${BASE:-}" =~ ^[0-9a-f]{40}$ || ! "${HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'lockfile-age: BASE と HEAD に40桁のコミット SHA が必要です。' >&2
  exit 2
fi
git cat-file -e "$BASE^{commit}"
git cat-file -e "$HEAD^{commit}"
ancestor=$(git merge-base "$BASE" "$HEAD")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git diff --name-only -z --no-renames --diff-filter=ACMT "$BASE...$HEAD" -- \
  pnpm-lock.yaml '**/pnpm-lock.yaml' > "$tmp/paths"
if [[ ! -s "$tmp/paths" ]]; then
  echo 'pnpm-lock.yaml の変更が無いので、検査した lockfile はありません。' >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi
# uv の設定ファイル探索と UV_* の上書きを無効にし、信頼済み action の場所で動かす。
while IFS= read -r variable; do
  unset "$variable"
done < <(compgen -v UV_ || true)
ACTION_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
uv --no-config --directory "$ACTION_ROOT" python install 3.12 </dev/null
regular_file() {
  local mode
  mode=$(git ls-tree --format='%(objectmode)' "$1" -- "$2")
  [[ "$mode" == 100644 || "$mode" == 100755 ]]
}
status=0
pairs=()
index=0
while IFS= read -r -d '' path; do
  echo "検査する lockfile: $path"
  if ! regular_file "$HEAD" "$path"; then
    printf 'lockfile-age: %s は通常ファイルではありません。\n' "$path" >&2
    status=1
    continue
  fi
  git show "$HEAD:$path" > "$tmp/head-$index.yaml"
  if regular_file "$ancestor" "$path"; then
    git show "$ancestor:$path" > "$tmp/base-$index.yaml"
  fi
  pairs+=(--pair "$tmp/head-$index.yaml" "$tmp/base-$index.yaml")
  index=$((index + 1))
done < "$tmp/paths"
# 1回の CLI で全 lockfile を検査する。stdin はループや呼び出し元から引き継がない。
if ((${#pairs[@]})); then
  if ! uv --no-config --directory "$ACTION_ROOT" run --frozen --no-dev --python 3.12 \
    lockfile-age "${pairs[@]}" </dev/null; then
    status=1
  fi
fi
exit "$status"
