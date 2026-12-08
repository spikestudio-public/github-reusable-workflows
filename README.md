# github-reusable-workflows

spikestudio の各リポジトリに配る required workflow・reusable workflow・composite action をここに置きます。配布物の置き場所と GitHub 設定の担当は [AGENTS.md](AGENTS.md) を参照してください。

呼び方（required workflow を `workflow_call` で呼ぶときの入力を含む）は [docs/consuming.md](docs/consuming.md)、リリースと展開の手順は [docs/release.md](docs/release.md) にあります。

## 配っているもの

| 種類 | ファイル | 内容 |
| --- | --- | --- |
| required workflow | `.github/workflows/required-lockfile-age.yml` | PR の `pnpm-lock.yaml` に新しく入った版を、npm の公開から 7 日経つまで止める |
| composite action | `.github/actions/lockfile-age/` | 上の検査の本体。Python のコードは `src/reusable_workflows/` にある |
| required workflow | `.github/workflows/required-terraform-lock.yml` | PR で変えた Terraform root module の lockfile を `terraform init -lockfile=readonly` で確かめる。導入先の CI や開発者の手元の `init -upgrade` は止めない |
| composite action | `.github/actions/terraform-lock/` | 上の検査の本体。Python のコードは `src/reusable_workflows/` にある |
| required workflow | `.github/workflows/required-dependency-review.yml` | 既知の脆弱性がある依存を足す・上げる PR を止める。例外は各リポジトリの `.github/dependency-review-exceptions.yml` に書く |
| composite action | `.github/actions/dependency-review-exceptions/` | 上の検査の例外を、マージ先のブランチから読んで形を確かめる |
| required workflow | `.github/workflows/required-zizmor-pinning.yml` | PR で変更した workflow と action に、SHA または digest で固定していない参照があると止める |
| composite action | `.github/actions/zizmor-pinning/` | 上の検査の本体。zizmor の指摘を annotation と job summary に出す |
| reusable workflow | `.github/workflows/reusable-renovate.yml` | 自社で動かす Renovate を、組織の Renovate 用の GitHub App で動かす。組織ごとに 1 つのリポジトリの定期実行から呼ぶ。組織の運用担当者が `default-preset` を渡すと、`renovate.json` が無いリポジトリにも共通の設定を当てる |
| Renovate の共通の設定 | `renovate/default.json` | 依存の更新の PR の作り方と、自動でマージする範囲。各リポジトリの `renovate.json` の `extends` か、定期実行の `default-preset` で読む |
