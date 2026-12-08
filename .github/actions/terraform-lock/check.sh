#!/usr/bin/env bash
# 比較するコミットを固定し、変えた Terraform のファイルだけを渡す。
set -euo pipefail
if [[ ! "${BASE:-}" =~ ^[0-9a-f]{40}$ || ! "${HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'terraform-lock: BASE と HEAD に40桁のコミット SHA が必要です。' >&2
  exit 2
fi
tmp=$(mktemp -d)
command_token=
cleanup() {
  rm -rf "$tmp"
  if [[ -n "$command_token" ]]; then
    printf '::%s::\n' "$command_token"
  fi
}
trap cleanup EXIT
# Terraform と Git の診断は PR のファイル名や行を含む。
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  command_token=$(openssl rand -hex 16)
  printf '::stop-commands::%s\n' "$command_token"
fi
git cat-file -e "$BASE^{commit}"
git cat-file -e "$HEAD^{commit}"
# rename を delete と add に分け、移動元と移動先の両ディレクトリを検査する。
git diff --name-status -z --no-renames --diff-filter=ADMT "$BASE...$HEAD" -- \
  ":(glob)**/*.tf" ":(glob)**/*.tf.json" ":(glob)**/.terraform.lock.hcl" > "$tmp/changes"
if [[ ! -s "$tmp/changes" ]]; then
  echo "変更した Terraform のファイルはありません。"
  exit 0
fi
# uv の設定ファイル探索と UV_* の上書きを無効にし、信頼済み action の場所で動かす。
while IFS= read -r variable; do
  unset "$variable"
done < <(compgen -v UV_ || true)
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
uv --no-config --directory "$root" python install 3.12 </dev/null
uv --no-config --directory "$root" run --isolated --frozen --no-dev --python 3.12 \
  terraform-lock "$PWD" "$HEAD" "$tmp/changes" </dev/null
