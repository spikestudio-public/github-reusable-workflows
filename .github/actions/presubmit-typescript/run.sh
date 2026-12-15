#!/usr/bin/env bash
# presubmit の TypeScript の検査を、規約の場所にある設定ファイルから組み立てて走らせる（docs/consuming.md の「presubmit」）。
# $1 は区分。static は型検査・lint・整形の確認、unit は unit テストの全件、changed は PR で追加・変更した
# integration テストと受け入れテストだけを走らせる。落ちた検査があっても残りを走らせ、最後にまとめて失敗にする。
set -euo pipefail
# shellcheck source=SCRIPTDIR/conventions.sh
source "$(dirname "${BASH_SOURCE[0]}")/conventions.sh"
mode=${1:?区分（static・unit・changed）が要る}
if [[ ! "${BASE:-}" =~ ^[0-9a-f]{40}$ || ! "${HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'presubmit-typescript: BASE と HEAD に40桁のコミット SHA が必要です。' >&2
  exit 2
fi
case "${PACKAGE_MANAGER:-}" in
  pnpm) runner=(pnpm exec) ;;
  npm) runner=(npx --no-install) ;;
  *)
    echo "presubmit-typescript: PACKAGE_MANAGER が pnpm か npm ではありません: ${PACKAGE_MANAGER:-}" >&2
    exit 2
    ;;
esac
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=()

# ディレクトリ $1 で、導入先が入れた道具を走らせる。落ちたら記録して続ける。
check() {
  local dir=$1 label=$2
  shift 2
  echo "::group::${label}（${dir}）"
  if (cd "$dir" && "${runner[@]}" "$@"); then
    echo "::endgroup::"
  else
    echo "::endgroup::"
    echo "::error::$label が落ちました（${dir}）"
    failed+=("${label}（${dir}）")
  fi
}

configs() {
  tracked_configs "$HEAD" "$1"
}

dirs() {
  local config
  while IFS= read -r config; do dir_of "$config"; done < <(configs "$1")
}

# 設定のあるディレクトリのうち、ほかの設定のあるディレクトリの下に無いものだけを出す。
# ESLint（v10 から）と Prettier は、ファイルごとに最も近い設定を自分で探すので、上のディレクトリで 1 回走らせれば下も検査する。
top_dirs() {
  local kept=() dir parent
  while IFS= read -r dir; do
    for parent in ${kept[@]+"${kept[@]}"}; do
      if under "$parent" "$dir"; then continue 2; fi
    done
    kept+=("$dir")
  done < <(sort -u)
  if ((${#kept[@]})); then printf '%s\n' "${kept[@]}"; fi
}

# 正規表現の特殊文字を、文字そのものとして読ませる。Playwright は引数を正規表現としてファイルのパスに当てる。
regex_escape() {
  sed -E 's/[][\.^$*+?(){}|/]/\\&/g'
}

# $1 の一覧（絶対パス）のうち、PR で追加・変更したファイルを、ディレクトリ $2 からの相対パスで出す。
select_changed() {
  local root
  root=$(cd "$2" && pwd)
  sort -u "$1" | grep -Fxf "$tmp/changed" | sed "s#^$root/##" || true
}

case "$mode" in
  static)
    while IFS= read -r dir; do
      check "$dir" "型検査" tsc --noEmit -p tsconfig.json
    done < <(dirs "$TSCONFIG" | sort -u)
    while IFS= read -r dir; do
      check "$dir" "lint" eslint . --max-warnings 0
    done < <(dirs "$ESLINT_CONFIG" | top_dirs)
    while IFS= read -r dir; do
      check "$dir" "整形の確認" prettier --check .
    done < <(dirs "$PRETTIER_CONFIG" | top_dirs)
    ;;
  unit)
    # Vitest の設定はディレクトリをまたいで継がないので、設定ごとに 1 回走らせる。
    found=false
    while IFS= read -r dir; do
      found=true
      check "$dir" "unit テスト" vitest run
    done < <(dirs "$VITEST_UNIT_CONFIG" | sort -u)
    if [[ "$found" == false ]]; then
      echo 'vitest.config.* が無いので、unit テストは走らせません。' >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
    fi
    ;;
  changed)
    # 消したファイルも含めて、PR が変えたファイルを絶対パスで並べる。--no-renames なので、名前の変更は旧パスと新パスの 2 つになる。
    git diff --name-only -z --no-renames "$BASE...$HEAD" |
      while IFS= read -r -d '' path; do printf '%s\n' "$PWD/$path"; done > "$tmp/changed"
    changed=()
    while IFS= read -r path; do changed+=("$path"); done < "$tmp/changed"
    # integration テスト: Vitest の related が、変えたファイルを import でたどるテストを選ぶ（https://vitest.dev/guide/cli#vitest-related）。
    # 消したファイルを import していたテストも選ぶ。package.json や Vitest の設定を変えたときは、Vitest の
    # forceRerunTriggers の既定で全件を走らせる（https://vitest.dev/config/forcereruntriggers）。
    while IFS= read -r config; do
      check "$(dir_of "$config")" "integration テスト" \
        vitest related --run --passWithNoTests --config "${config##*/}" "${changed[@]}"
    done < <(configs "$VITEST_INTEGRATION_CONFIG")
    # 受け入れテスト: 重いので、PR で追加・変更した受け入れテストのファイル自身だけを走らせる（devflow#1 の US-1-presubmit、#78）。
    # 設定が選ぶテストのファイルを道具に数えさせ、変えたファイルと突き合わせる。
    while IFS= read -r config; do
      dir=$(dir_of "$config")
      name=${config##*/}
      if ! (cd "$dir" && "${runner[@]}" vitest list --config "$name" --filesOnly --json="$tmp/list.json" > /dev/null); then
        echo "::error::テストの一覧を作れません（${config}）"
        failed+=("受け入れテストの一覧（${config}）")
        continue
      fi
      jq -r '.[].file' "$tmp/list.json" > "$tmp/files"
      selected=()
      while IFS= read -r path; do selected+=("$path"); done < <(select_changed "$tmp/files" "$dir")
      if ((${#selected[@]} == 0)); then continue; fi
      check "$dir" "受け入れテスト" vitest run --config "$name" "${selected[@]}"
    done < <(configs "$VITEST_ACCEPTANCE_CONFIG")
    while IFS= read -r config; do
      dir=$(dir_of "$config")
      name=${config##*/}
      if ! (cd "$dir" && PLAYWRIGHT_JSON_OUTPUT_NAME="$tmp/pw.json" "${runner[@]}" playwright test --config "$name" --list --reporter=json > /dev/null); then
        echo "::error::テストの一覧を作れません（${config}）"
        failed+=("受け入れテストの一覧（${config}）")
        continue
      fi
      jq -r '.config.rootDir as $root | .suites[] | "\($root)/\(.file)"' "$tmp/pw.json" > "$tmp/files"
      selected=()
      while IFS= read -r path; do
        selected+=("$path")
      done < <(select_changed "$tmp/files" "$dir" | regex_escape | sed 's/$/$/')
      if ((${#selected[@]} == 0)); then continue; fi
      # ブラウザは、走らせる受け入れテストがあるときだけ入れる。
      if ! (cd "$dir" && "${runner[@]}" playwright install --with-deps); then
        failed+=("ブラウザの準備（${config}）")
        continue
      fi
      check "$dir" "受け入れテスト" playwright test --config "$name" "${selected[@]}"
    done < <(configs "$PLAYWRIGHT_CONFIG")
    ;;
  *)
    echo "presubmit-typescript: 知らない区分です: $mode" >&2
    exit 2
    ;;
esac
if ((${#failed[@]})); then
  printf '::error::落ちた検査: %s\n' "${failed[*]}"
  exit 1
fi
