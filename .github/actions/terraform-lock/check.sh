#!/usr/bin/env bash
# PR のコードや設定は実行しない。git の blob と tree だけを読む。
set -euo pipefail
if [[ ! "${BASE:-}" =~ ^[0-9a-f]{40}$ || ! "${HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'terraform-lock: BASE と HEAD に40桁のコミット SHA が必要です。' >&2
  exit 2
fi
git cat-file -e "$BASE^{commit}"
git cat-file -e "$HEAD^{commit}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# Terraform のファイルと、init を書きうるファイルの変更を、変更前後の blob つきで NUL 区切りで取り出す。
# 名前を変えたファイルは、変える前のファイルと比べるため R として取り出す。
# 種類ごとの読み方は src/reusable_workflows/terraform_lock.py の reader が決める。
git diff --raw --no-abbrev -z -M --diff-filter=ADMRT "$BASE...$HEAD" -- \
  ':(glob)**/*.tf' ':(glob)**/*.tf.json' ':(glob)**/.terraform.lock.hcl' \
  ':(glob).github/workflows/*.yml' ':(glob).github/workflows/*.yaml' \
  ':(glob)**/action.yml' ':(glob)**/action.yaml' \
  ':(glob)**/*.sh' ':(glob)**/*.bash' \
  ':(glob)**/Taskfile.yml' ':(glob)**/Taskfile.yaml' ':(glob)**/taskfile.yml' ':(glob)**/taskfile.yaml' \
  ':(glob)**/mise.toml' ':(glob)**/.mise.toml' ':(glob)**/.mise/config.toml' ':(glob)**/mise/config.toml' \
  ':(glob)**/.config/mise.toml' ':(glob)**/.config/mise/config.toml' \
  ':(glob)**/.mise/tasks/**' ':(glob)**/mise/tasks/**' ':(glob)**/.config/mise/tasks/**' \
  ':(glob)**/mise-tasks/**' ':(glob)**/.mise-tasks/**' > "$tmp/changes"
if [[ ! -s "$tmp/changes" ]]; then
  echo 'Terraform のファイルと、init を書きうるファイルの変更はありません。' >> "$GITHUB_STEP_SUMMARY"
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
