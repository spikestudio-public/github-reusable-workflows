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

`required-lockfile-age.yml` と `required-dependency-review.yml` をそれ以外のイベント（`push` など）から呼ぶときは、比較元の `base` と検査する `head` に 40 桁の commit SHA を両方渡す。どちらかが空だと検査は失敗する。`required-dependency-review.yml` は、PR と merge group のイベントから呼ばれたときは `base` と `head` を無視し、イベントの値を使う。

`required-dependency-review.yml` は PR に直し方をコメントするので、呼ぶジョブに `contents: read` と `pull-requests: write` の両方が要る。

```yaml
on: pull_request
jobs:
  lockfile-age:
    permissions:
      contents: read
    uses: <ミラーの組織>/github-reusable-workflows/.github/workflows/required-lockfile-age.yml@<SHA> # v9
```

## Dependency Review の例外

`required-dependency-review.yml` は、既知の脆弱性がある依存を足す・上げる PR を、重大度に関係なく止める。直せる版が無いなどで通したい advisory は、各リポジトリの `.github/dependency-review-exceptions.yml` に ID と理由を書く。

```yaml
version: 1
allow-ghsas:
  - id: GHSA-xxxx-xxxx-xxxx
    reason: 直せる版が無い。修正版が出たら外す
```

- workflow は、このファイルを PR のマージ先のブランチから読む。止まった PR の中で例外を足しても効かないので、別の PR で足してマージ先にマージしてから、止まった run を再実行する。
- ファイルが無ければ例外 0 件として検査する。形が違う（空のファイル、`version: 1` が無い、知らない項目がある、`id` が `GHSA-` の形でない、`reason` が空、`id` が重複している）と、検査せずに失敗にする。
- 通るのは書いた advisory だけで、重大度の閾値や対象の範囲は各リポジトリから変えられない。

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
