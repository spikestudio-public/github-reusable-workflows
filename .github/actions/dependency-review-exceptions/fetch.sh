#!/usr/bin/env bash
# マージ先の ref の .github/dependency-review-exceptions.yml を API で読み、形を確かめて
# allow-ghsas を GITHUB_OUTPUT に書く。PR の変更後（head）は読まない。PR のコードは checkout も実行もしない。
#
# ファイルが無いと確かめたときは例外 0 件。ref を解決できない・API が失敗した・形が違うときは失敗にする
# （検査の条件を読めないまま、Dependency Review を動かさないため）。
set -euo pipefail
fail() {
  echo "::error::Dependency Review の例外を読めませんでした: $1"
  exit 1
}
[[ "${REPOSITORY:-}" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] \
  || fail "リポジトリの名前が owner/name の形ではありません: ${REPOSITORY:-}"
# タグや PR の ref（refs/pull/...）は受けない。ブランチ名は URL エンコードして API に渡す。
if [[ ! "${REF:-}" =~ ^([0-9a-f]{40}|refs/heads/[^[:cntrl:]]+)$ ]]; then
  fail "ref は 40 桁の commit SHA か refs/heads/<ブランチ> にします: ${REF:-}"
fi
[[ -n "${TOKEN:-}" ]] || fail 'トークンがありません。'
api="${GITHUB_API_URL:-https://api.github.com}/repos/$REPOSITORY"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
get() {
  curl -sS --max-time 30 -o "$1" -w '%{http_code}' \
    -H "Authorization: Bearer $TOKEN" -H "Accept: $2" "$3" || echo 000
}
# 先に ref を commit に解決する。リポジトリや ref が読めないときの 404 を、ファイルが無いときの 404 と分けるため。
# ブランチは Git refs API で完全一致のものだけを解決する（名前の途中までで別のブランチに当たらない）。
if [[ "$REF" == refs/heads/* ]]; then
  branch=$(jq -rn --arg b "${REF#refs/heads/}" '$b | @uri')
  code=$(get "$tmp/ref.json" application/vnd.github+json "$api/git/ref/heads/$branch")
  [[ "$code" == 200 ]] || fail "マージ先の ${REF} を commit に解決できませんでした（HTTP ${code}）。"
  sha=$(jq -r --arg ref "$REF" \
    'if type == "object" and .ref == $ref and .object.type == "commit" then .object.sha else empty end' \
    "$tmp/ref.json" 2>/dev/null || true)
else
  code=$(get "$tmp/commit.json" application/vnd.github+json "$api/commits/$REF")
  [[ "$code" == 200 ]] || fail "マージ先の ${REF} を commit に解決できませんでした（HTTP ${code}）。"
  sha=$(jq -r --arg ref "$REF" 'if type == "object" and .sha == $ref then .sha else empty end' \
    "$tmp/commit.json" 2>/dev/null || true)
fi
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || fail "マージ先の ${REF} の commit SHA を読めませんでした。"
# 解決した commit の Git ツリーを辿り、.github とファイルが無いと確かめたときだけ例外 0 件にする。
# contents API の 404 は、ファイルが無いときと読めないときを見分けられないため使わない。
# どの API も 200 以外は失敗にする。
file="$tmp/exceptions.yml"
# <tree の SHA> <名前> を読み、mode・kind・object に入れる（無ければ object は空）。
# fail で止まれるように、$(...) の中では呼ばない。
tree_entry() {
  local code entry
  mode="" kind="" object=""
  code=$(get "$tmp/tree.json" application/vnd.github+json "$api/git/trees/$1")
  [[ "$code" == 200 ]] || fail "マージ先の commit ${sha} のツリーを読めませんでした（HTTP ${code}）。"
  entry=$(jq -er --arg name "$2" '
    if type == "object" and .truncated == false and (.tree | type) == "array"
    then ([.tree[] | select(.path == $name) | "\(.mode) \(.type) \(.sha)"] | first // "")
    else error("unexpected") end' "$tmp/tree.json" 2>/dev/null) \
    || fail "マージ先の commit ${sha} のツリーの形が想定と違います。"
  [[ -n "$entry" ]] || return 0
  read -r mode kind object <<< "$entry"
  # 名前が一致した項目は、SHA が読めなければ「無い」ではなく読めなかったとして止める。
  [[ "$object" =~ ^[0-9a-f]{40}$ && -n "$mode" && -n "$kind" ]] \
    || fail "マージ先の commit ${sha} のツリーの $2 の項目を読めませんでした。"
}
missing() {
  rm -f "$file"
  echo "マージ先の commit ${sha} に .github/dependency-review-exceptions.yml が無いので、例外はありません。"
}
tree_entry "$sha" .github
if [[ -z "$object" ]]; then
  missing
elif [[ "$kind" != tree ]]; then
  fail "マージ先の commit ${sha} の .github がディレクトリではありません。"
else
  tree_entry "$object" dependency-review-exceptions.yml
  if [[ -z "$object" ]]; then
    missing
  elif [[ "$kind" != blob || ! "$mode" =~ ^(100644|100755)$ ]]; then
    fail "マージ先の commit ${sha} の .github/dependency-review-exceptions.yml が通常のファイルではありません。"
  else
    code=$(get "$file" application/vnd.github.raw "$api/git/blobs/$object")
    [[ "$code" == 200 ]] \
      || fail "マージ先の commit ${sha} の .github/dependency-review-exceptions.yml を読めませんでした（HTTP ${code}）。"
    echo "マージ先の commit ${sha} の .github/dependency-review-exceptions.yml を読みました。"
  fi
fi
# uv の設定ファイル探索と UV_* の上書きを無効にし、信頼済み action の場所で動かす。
while IFS= read -r variable; do
  unset "$variable"
done < <(compgen -v UV_ || true)
ACTION_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
uv --no-config --directory "$ACTION_ROOT" python install 3.12 </dev/null
ids=$(uv --no-config --directory "$ACTION_ROOT" run --frozen --no-dev --python 3.12 \
  dependency-review-exceptions "$file" </dev/null) || exit 1
echo "allow-ghsas=$ids" >> "$GITHUB_OUTPUT"
