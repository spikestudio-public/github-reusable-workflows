#!/usr/bin/env bash
# AC-49-7: 実際の workflow_call から、3 種類の commit 間の検査と結果を確かめる。
set -euo pipefail
case "$SELF_TEST" in
  matching|missing|mismatch) ;;
  *) echo "未知の Terraform lockfile self-test です。" >&2; exit 2 ;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fixture="$GITHUB_ACTION_PATH/../../../tests/fixtures/terraform-lock/random.lock.hcl"
cd "$work"
git init -q
git -c user.name=Self-test -c user.email=self-test@example.invalid commit -qm base --allow-empty
BASE=$(git rev-parse HEAD)
constraint="3.7.2"
if [[ "$SELF_TEST" == mismatch ]]; then
  constraint="3.6.3"
fi
printf 'terraform {\n  backend "local" {}\n  required_providers {\n    random = { source = "hashicorp/random", version = "%s" }\n  }\n}\n' "$constraint" > main.tf
if [[ "$SELF_TEST" != missing ]]; then
  cp "$fixture" .terraform.lock.hcl
fi
git add .
git -c user.name=Self-test -c user.email=self-test@example.invalid commit -qm head
HEAD=$(git rev-parse HEAD)
export BASE HEAD
status=0
bash "$GITHUB_ACTION_PATH/check.sh" > result.log 2>&1 || status=$?
cat result.log
case "$SELF_TEST" in
  matching) [[ "$status" == 0 ]] && grep -Fq "Terraform has been successfully initialized" result.log ;;
  missing) [[ "$status" == 1 ]] && grep -Fq "Provider dependency changes detected" result.log ;;
  mismatch) [[ "$status" == 1 ]] && grep -Fq "does not match configured version constraint" result.log ;;
esac
