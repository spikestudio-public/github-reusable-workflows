# shellcheck shell=bash disable=SC2034  # 変数は、読み込む detect.sh と run.sh が使う。
# presubmit の TypeScript の規約。detect.sh と run.sh が読む。
# 各道具が自分で探す設定ファイルの名前を、そのまま規約にする（docs/consuming.md の「presubmit」）。
TSCONFIG='tsconfig\.json'
# ESLint の flat config（https://eslint.org/docs/latest/use/configure/configuration-files）
ESLINT_CONFIG='eslint\.config\.(js|mjs|cjs|ts|mts|cts)'
# Prettier の設定ファイル（https://prettier.io/docs/configuration）
PRETTIER_CONFIG='(\.prettierrc(\.(json|json5|ya?ml|toml|js|cjs|mjs|ts|cts|mts))?|prettier\.config\.(js|cjs|mjs|ts|cts|mts))'
# Vitest の設定ファイル（https://vitest.dev/config/）。unit は既定の名前、integration と受け入れテストは
# 名前の中に層を書いた設定を --config で渡す（helix-saas が使っている形）。
JS_EXT='(js|mjs|cjs|ts|mts|cts)'
VITEST_UNIT_CONFIG="vitest\\.config\\.$JS_EXT"
VITEST_INTEGRATION_CONFIG="vitest\\.integration\\.config\\.$JS_EXT"
VITEST_ACCEPTANCE_CONFIG="vitest\\.acceptance\\.config\\.$JS_EXT"
# Playwright の設定ファイル（https://playwright.dev/docs/test-configuration）。受け入れテストとして扱う。
PLAYWRIGHT_CONFIG="playwright\\.config\\.$JS_EXT"

# 名前が正規表現 $2 に一致する、コミット $1 の追跡ファイルを 1 行ずつ出す。
tracked_configs() {
  git ls-tree -r -z --name-only "$1" | tr '\0' '\n' | grep -E "(^|/)$2\$" || true
}

# ファイルのパスを、それを含むディレクトリ（直下なら .）に変える。
dir_of() {
  local path=$1
  if [[ "$path" == */* ]]; then printf '%s\n' "${path%/*}"; else printf '.\n'; fi
}

# ディレクトリ $1 の下（そのものを含む）にファイル $2 があるか。
under() {
  [[ "$1" == . || "$2" == "$1"/* ]]
}
