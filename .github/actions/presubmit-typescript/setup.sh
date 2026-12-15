#!/usr/bin/env bash
# 導入先の lockfile からパッケージマネージャーを、版のファイルから Node.js の版を選ぶ。
# lockfile が無いと、CI で手元と同じ依存を入れられないので失敗にする。
set -euo pipefail
if [[ -f pnpm-lock.yaml ]]; then
  manager=pnpm
elif [[ -f package-lock.json ]]; then
  manager=npm
else
  echo '::error::直下に pnpm-lock.yaml か package-lock.json がありません。presubmit は lockfile どおりに依存を入れます（docs/consuming.md の「presubmit」）。'
  exit 1
fi
if [[ "$manager" == pnpm ]] && ! jq -e '(.packageManager // "") | startswith("pnpm@")' package.json > /dev/null 2>&1; then
  echo '::error::package.json の packageManager に pnpm の版（例: "pnpm@10.6.4"）を書いてください。'
  exit 1
fi
# actions/setup-node が読める版のファイルのうち、最初に見つかったものを使う。
version_file=
for candidate in .node-version .nvmrc .tool-versions mise.toml package.json; do
  if [[ -f "$candidate" ]]; then version_file=$candidate; break; fi
done
{
  echo "package-manager=$manager"
  echo "node-version-file=$version_file"
} >> "$GITHUB_OUTPUT"
