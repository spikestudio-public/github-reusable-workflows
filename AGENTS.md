# github-reusable-workflows

コードを書く前に [engineering-standards の規約](https://github.com/spikestudio/engineering-standards/tree/main/docs/conventions) で変更に関係するものを読み、レビューでは [コード](https://github.com/spikestudio/engineering-standards/blob/main/CODE_REVIEW.md) と [文書](https://github.com/spikestudio/engineering-standards/blob/main/DOCUMENT_REVIEW.md) の条件を確かめる。

Issue の分け方・PR の出し方・セッションの管理は [作業の規約](https://github.com/spikestudio/engineering-standards/blob/main/docs/conventions/workflow.md)、エージェントとモデルの選び方は [エージェントの規約](https://github.com/spikestudio/engineering-standards/blob/main/docs/conventions/agents.md) を参照する。

## リポジトリの境界

責務の正本は [spikestudio/guardrail の README](https://github.com/spikestudio/guardrail#readme) の表に置く。持ち主は「どこで効くか」で決める。

`github-reusable-workflows` は、他のリポジトリの Actions の中で動く required workflow・reusable workflow・composite action の中身と、版を固定する `v*` タグを持つ。

`guardrail` は、各リポジトリの中に置くファイル（検査・テンプレート・setup・doctor、配る workflow を呼ぶ薄い `ci.yml` など）を持つ。`devflow` は、手元とエージェントで使う作業の進め方を持つ。リポジトリに置くが Actions で動くファイルは、置くのが `guardrail`、中身を持つのが `github-reusable-workflows` である。

`corporate-iac` は AWS と GitHub の設定を管理し、必須 workflow をどのリポジトリにどの ref で効かせるかを決める。Terraform で書けない設定のあるべき値も持つ。`github-security-monitoring` は組織の設定を読み、`corporate-iac` が持つあるべき値との差や脆弱性アラートを報告するが、設定を書き換えない。

このリポジトリの Actions の access level、ruleset、タグの保護、environment は `corporate-iac` の Terraform が持つ。
このリポジトリから GitHub の API でそれらの設定を変えない。

現行の development を配布する `engineering-standards` は、作業の進め方を `devflow` に、ガードレールを `guardrail` に、Actions で動く検査の中身を `github-reusable-workflows` に、組織の設定を `corporate-iac` に移した後に廃止する。既存のセキュリティ基準を持つ `security-baseline` も、設定を `corporate-iac` に、workflow・action を `github-reusable-workflows` に、監視を `github-security-monitoring` に移した後に廃止する。

## 置き場所と名前

| 種類 | 置き場所と名前 |
| --- | --- |
| 配る required workflow | `.github/workflows/required-<name>.yml` |
| 配る reusable workflow | `.github/workflows/reusable-<name>.yml` |
| 配る composite action | `.github/actions/<name>/action.yml` |
| 配る Renovate の共通の設定 | `renovate/<name>.json` |
| このリポジトリ専用の workflow（CI・試験・リリース） | `.github/workflows/internal-<name>.yml` |

workflow は `.github/workflows/` の直下に置く。配る workflow を足すときは、同じ PR で `workflow_call` を通して確かめる self-test も足す。

現行の development の CI と検査のファイルはこのリポジトリに写さない。開発プラグインから未導入の案内が出ても、`development:setup` で現行の CI を入れない。このリポジトリの検査は `internal-ci.yml`（必須チェック `internal-ci-required`）と `internal-main.yml`（zizmor の警告）で走る。手元では `mise run lint:workflows`・`mise run lint:security`・`mise run test:python` で workflow lint・オフラインの zizmor・Python の検査を実行する。オンライン検査、リリース、展開については [docs/release.md](docs/release.md) を参照する。

## 配るものの書き方

- 外部の action と reusable workflow は完全な commit SHA で固定し、版を行末のコメントに書く（`uses: actions/checkout@<SHA> # v7.0.1`）。顧客の組織が SHA 固定を強制すると、その強制は呼ばれた側の中の参照にも及ぶ。
- 同じリポジトリの workflow と action は `$/` で参照する（`uses: $/.github/actions/<name>`）。`$/` は、実行中の workflow のリポジトリの、実行中の commit を checkout なしで指す。取得には、ジョブに `contents: read` が要る。
- workflow の先頭に `permissions: {}` を置き、ジョブごとに要る権限だけを与える。checkout は `persist-credentials: false` にする。
- ジョブに `timeout-minutes` を付ける。式の値は `run:` に直接書かず、`env:` を通して渡す。
- `internal-*` のジョブは `if: github.repository == 'spikestudio/github-reusable-workflows'` で絞り、ミラーでは動かさない。

## public ミラー

配るものは、`spikestudio` の外の組織に置く public ミラーから、顧客の組織が呼んでも動く形にする。ミラーにはリリースのタグが指す commit を書き換えずに push する。

正本を名指しする参照を配布物に残さない。たとえば reusable workflow が同じリポジトリの composite action を `spikestudio/github-reusable-workflows/.github/actions/<name>@<ref>` で呼ぶと、ミラー経由でも顧客側から private の正本を読みにいくため解決できない。単に `./` に変えると呼び出し元のチェックアウトを指すので、`$/` で書く。別のリポジトリから呼んでも、`$/` は呼ばれた側（ミラーから呼べばミラー）の commit に解決される（[#2](https://github.com/spikestudio/github-reusable-workflows/issues/2) で確かめた）。ミラーへの push は `internal-mirror.yml` が行う。

## PR のマージ

このリポジトリの PR は、ほぼすべてが `.github/` の CI を変える「守りの設定の変更」に当たる。[AI 駆動開発の戦略の PR のトリアージ](https://github.com/spikestudio/engineering-standards/blob/main/docs/strategy/ai-driven-development.md#pr-%E3%81%AE%E3%83%88%E3%83%AA%E3%82%A2%E3%83%BC%E3%82%B8) に従い、該当する PR は検査と仕上げのレビューが通っても、人の承認を得てからマージする。

人の承認は、main の ruleset（承認 1 件、最後の push をした人以外）で止める。このリポジトリでは `hold-merge` のラベルを使わない。
