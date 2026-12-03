# 配る workflow の呼び方

## spikestudio の組織のリポジトリ

必須 workflow は、corporate-iac の ruleset が `vN` で効かせるので、各リポジトリで呼ぶ必要はない。reusable workflow は、正本を SHA で固定して呼ぶ。

```yaml
jobs:
  example:
    uses: spikestudio/github-reusable-workflows/.github/workflows/reusable-<name>.yml@<SHA> # v9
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
