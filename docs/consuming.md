# 配る workflow の呼び方

## spikestudio の組織のリポジトリ

必須 workflow は、corporate-iac の ruleset が `vN` で効かせるので、各リポジトリで呼ぶ必要はない。reusable workflow は、正本を SHA で固定して呼ぶ。

```yaml
jobs:
  example:
    uses: spikestudio/github-reusable-workflows/.github/workflows/reusable-<name>.yml@<SHA> # v9
```

## required workflow を workflow_call で呼ぶとき

`required-<name>.yml` は、組織の ruleset が PR と merge group で動かす前提で書いている。ruleset を使えない組織から `workflow_call` で呼ぶときは、PR（`pull_request`）か merge group（`merge_group`）のイベントの workflow から呼ぶ。そのとき SHA はイベントから決まるので、入力は要らない。

`required-lockfile-age.yml` をそれ以外のイベント（`push` など）から呼ぶときは、比較元の `base` と検査する `head` に 40 桁の commit SHA を両方渡す。どちらかが空だと検査は失敗する。

```yaml
on: pull_request
jobs:
  lockfile-age:
    permissions:
      contents: read
    uses: <ミラーの組織>/github-reusable-workflows/.github/workflows/required-lockfile-age.yml@<SHA> # v9
```

## 顧客の組織のリポジトリ

spikestudio の外の組織に置く public ミラーから呼ぶ。ミラーには、正本のリリースのタグが指す commit が書き換えずに入っているので、`vN` と SHA は正本と同じになる。配るものは同じリポジトリの action を `$/` で参照しているので、ミラーから呼ぶとミラーの中の action が使われ、private の正本は読みにいかない。

```yaml
jobs:
  example:
    permissions:
      contents: read
    uses: <ミラーの組織>/github-reusable-workflows/.github/workflows/reusable-<name>.yml@<SHA> # v9
```

- 版は完全な commit SHA で固定し、行末に `vN` を書く。顧客の組織が SHA 固定を強制していても通る。
- `$/` で参照する action の取得に、呼ぶジョブの `contents: read` が要る。
- 版の更新は Dependabot に任せる。SHA と行末の `vN` を一緒に書き換える。

```yaml
# .github/dependabot.yml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
    cooldown:
      default-days: 7
```
