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

`required-lockfile-age.yml`、`required-dependency-review.yml`、`required-terraform-lock.yml` をそれ以外のイベント（`push` など）から呼ぶときは、比較元の `base` と検査する `head` に 40 桁の commit SHA を両方渡す。どちらかが空だと検査は失敗する。`required-dependency-review.yml` と `required-terraform-lock.yml` は、PR と merge group のイベントから呼ばれたときは `base` と `head` を無視し、イベントの値を使う。

`required-dependency-review.yml` は PR に直し方をコメントするので、呼ぶジョブに `contents: read` と `pull-requests: write` の両方が要る。

```yaml
on: pull_request
jobs:
  lockfile-age:
    permissions:
      contents: read
    uses: <ミラーの組織>/github-reusable-workflows/.github/workflows/required-lockfile-age.yml@<SHA> # v9
```

## Terraform provider の公開日時

`required-terraform-provider-age.yml` は、呼ぶジョブに `contents: read` が要る。PR と merge group 以外から呼ぶときは `base` と `head` に 40 桁の commit SHA を両方渡す。PR と merge group では入力よりイベントの SHA を優先する。

検査は PR の分岐点からの差分を読み、変更された `.terraform.lock.hcl` ごとに、PR が追加した provider と、版または hash の集合を変えた provider の公開日時を確認する。hash だけを追加・置換・削除したときも、その版が検査を導入する前から lockfile に入っていた可能性があるので再検査する。hash の並べ替え、版の制約だけの変更、provider や lockfile の削除だけでは照会しない。

- 公開から 7 日（168 時間）未満の版を止める。npm の `required-lockfile-age.yml` と同じく、公開直後の問題が見つかるまでの時間を取る。
- `registry.terraform.io/hashicorp/*` は、HCSEC-2026-64 への対応として、2026-12-05 00:00 UTC 以降に公開した版を、7 日経過後も止める。
- 公開日時の照会先は `registry.terraform.io` だけを使う。そこから公開日時を確認できない版は止める。OpenTofu Registry や private registry の provider は対象外として通すのではなく、照会できないため止める。導入する担当者は、ruleset にこの検査を登録する前に、対象のリポジトリが使う Registry を確かめる。

止まったときは、ログに出たファイル・provider・版を確認する。日が浅い版は 7 日待って再実行するか、条件を満たす版を使って lockfile を作り直す。HashiCorp の停止に該当する場合は、停止日より前に公開され、かつ公開から 7 日経った版を選ぶか、該当する変更を取り下げる。公開日時を確認できない場合は、provider の配布元・版が合っているか確認し、Registry の一時障害なら復旧後に再実行する。

停止を解除するときは、このリポジトリの管理者が `src/reusable_workflows/terraform_provider_age.py` の HashiCorp の停止条件と対応するテスト・文書を変更し、[リリース手順](release.md)に従って新しい版を出す。その後、ruleset を管理する担当者は参照先の版を更新し、`workflow_call` を使う導入先は新しい commit SHA に更新する。呼び出し元の入力でこの停止を解除することはできない。

この検査は公開日時だけを確認する。同じ版の配布物が変わっていないか、hash が本物か、lockfile が Terraform の構成と一致しているかは確認しない。開発者の手元や導入先の CI で実行する `terraform init -upgrade` 自体も止めない。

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

## Terraform の lockfile

`required-terraform-lock.yml` は、PR の分岐点からの差分で `.tf`、`.tf.json`、`.terraform.lock.hcl` が変わったディレクトリを調べます。検査対象の commit で、ディレクトリ内の `terraform` block に `backend` か `cloud` があれば、root module として検査します。child module を変えたときに、それを呼ぶ root module まではたどりません。workflow は、backend も cloud も書いていないディレクトリと、`terragrunt.hcl` の変更そのものは検査しません。Terragrunt の unit が参照するディレクトリに `backend` か `cloud` を書いた Terraform の構成があれば、そのディレクトリは root module として検査します。

検査は、変更後のファイルを読み取り専用で渡したコンテナで `terraform init -backend=false -input=false -lockfile=readonly` を実行します。Terraform が外部 provider の lockfile を必要とするときや、記録した版が構成の版の条件を満たさないときは失敗します。たとえば、lockfile に `hashicorp/random` の 3.7.2 があり、構成の条件を `= 3.7.2` から `>= 3.7.2` に変えた PR は通ります。記録した版が新しい条件を満たすため、Terraform は lockfile の `constraints` 欄を更新せず、その版を使います。

外部 provider を使わない root module は、lockfile がもともとなくても通ります。ただし、root module を残して、コミット済みの lockfile を消したり、symlink やディレクトリに置き換えたりすると失敗します。

`.tf` や `.tf.json` が symlink の場合、検査はリポジトリ内の通常のファイルだけを読みます。リンク先がリポジトリの外にある場合や、存在しないなどの理由で読めない場合は、root module かどうかを決められないため、検査を失敗させます。

Terraform は state の backend と HCP Terraform の初期化を飛ばしますが、provider と module をダウンロードします。検査は認証情報を渡さず、Git submodule や Git LFS の内容も取得しません。認証が必要な private module を使う場合、初期化に Git submodule や Git LFS の内容が必要な場合、または `required_version` が検査用に固定した Terraform 1.17.1 と合わない場合は、lockfile の一致を確かめられないため失敗します。Terraform の診断を確認し、これらの依存関係が必須なら、この workflow をそのリポジトリの必須検査にできるかを管理担当者と確認してください。

検査は root module ごとに、コンテナ内の初期化を 5 分で打ち切ります。時間切れと Docker の起動失敗は、lockfile の不一致とは別に報告します。

lockfile が無い、または版の条件を満たさない場合は、root module のディレクトリで `terraform init` を実行して、できた `.terraform.lock.hcl` をコミットしてください。固定した版を変える必要がある場合は、検査でなく手元で `terraform init -upgrade` を実行します。CI と手元で OS が違い、CI 向けの hash が足りない場合は、`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64` などで必要な OS と CPU の組み合わせを記録してください。

この workflow は、導入先の CI が別に実行する `init -upgrade` や、開発者の手元での実行は止めません。導入先の CI で `-lockfile=readonly` を指定する対応は [devflow#29](https://github.com/spikestudio/devflow/issues/29)、CI のファイルと lockfile の変更を承認に回す対応は [corporate-iac#150](https://github.com/spikestudio/corporate-iac/issues/150) で扱います。

## Workflow と action の参照の固定

`required-zizmor-pinning.yml` は、PR や merge group の分岐点からの差分で変更した workflow と action を調べる。変更したファイルの中では、PR が変更していない行の参照も検査する。指摘があれば、ファイル・行・参照を annotation と job summary に出して失敗する。

外部の action・reusable workflow は commit SHA に、`docker://` や `container:` のイメージは digest に固定する。例外として、`spikestudio/github-reusable-workflows` と `spikestudio-public/github-reusable-workflows` の reusable workflow は、`v12` のような `vN` でも呼べる。検査が判定に使うのは zizmor の `unpinned-uses` と `unpinned-images` だけだ。

`workflow_call` で呼ぶジョブには `contents: read` が必要で、入力は省略できる。PR と merge group では、入力を渡してもイベントの `base` と `head` の SHA を使う。それ以外のイベントでは、`base` と `head` に 40 桁の commit SHA を渡すと、その分岐点からの差分を検査する。`head` を省くと `github.sha` を使い、`base` を省くと検査するコミットの全 workflow と action を調べる。

```yaml
on: pull_request
jobs:
  zizmor-pinning:
    permissions:
      contents: read
    uses: spikestudio-public/github-reusable-workflows/.github/workflows/required-zizmor-pinning.yml@<SHA> # vN
```

## presubmit

`required-presubmit.yml` は、devflow ガードレールの presubmit（[spikestudio/devflow#1](https://github.com/spikestudio/devflow/issues/1) の US-1-presubmit）を走らせる。導入先が決まった名前の設定ファイルとテストを置けば、検査の入口を書かなくても、workflow が検査を組み立てて走らせる。今扱うスタックは TypeScript だけである。

### 必須チェックの名前

組織の ruleset は、この workflow のパスを必須 workflow にし、ジョブ `presubmit-required` を必須のステータスチェックにして、最新の main に合わせることを求める（`strict_required_status_checks_policy: true`。[GitHub Docs: Available rules for rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)）。必須 workflow のルールだけでは、最新の main に合わせることを求められないためである。

`presubmit-required` は、すべての検査のジョブを待ち（`needs` と `if: always()`）、どれかが失敗・取り消し・飛ばされたら失敗する。飛ばされたジョブを成功と数えるのは、`detect` が成功し、そのジョブを起動しないと判定したとき（TypeScript が入っていない、integration テストと受け入れテストの設定が無い、PR に変更が無い）だけである。スタックや検査を足しても、workflow のパスと `presubmit-required` の名前は変わらないので、ruleset も導入先の必須チェックの設定も変わらない。`workflow_call` で呼ぶときのチェックの名前は、`<呼ぶジョブの名前> / presubmit-required` になる。

### スタックの判別

検査する commit に、git が追跡する `tsconfig.json` が 1 つでもあれば（入れ子のディレクトリを含む）、TypeScript が入っていると判定する。TypeScript は `tsconfig.json` のあるディレクトリをプロジェクトの根とする（[TypeScript Handbook, What is a tsconfig.json](https://www.typescriptlang.org/docs/handbook/tsconfig-json.html)）。`tsconfig.json` が無ければ、TypeScript の検査のジョブを起動せず、そのことを job summary に書く。判別はジョブ `detect` が行い、PR のコードは実行しない。

### 導入先が置くもの

導入先は、検査の入口（スクリプトや mise のタスク）を書かない。各道具が自分で探す名前の設定ファイルと、テストを置けば、workflow がそれを見つけて検査を組み立てる。規約の名前は、各道具の既定の名前に合わせ、integration テストと受け入れテストの設定の名前は helix-saas が使っている形に合わせた。

| 置くもの | 名前 | 走らせる検査 |
| --- | --- | --- |
| lockfile | 直下の `pnpm-lock.yaml` か `package-lock.json` | `pnpm install --frozen-lockfile` か `npm ci`。pnpm では、直下の `package.json` の `packageManager` に版を書く（[Corepack](https://nodejs.org/api/corepack.html) の形。[pnpm/action-setup](https://github.com/pnpm/action-setup) が読む） |
| Node.js の版 | 直下の `.node-version`・`.nvmrc`・`.tool-versions`・`mise.toml`・`package.json` のうち最初に見つかったもの | [actions/setup-node](https://github.com/actions/setup-node) の `node-version-file` で読む |
| TypeScript の設定 | `tsconfig.json`（どのディレクトリでも） | そのディレクトリで `tsc --noEmit -p tsconfig.json` |
| ESLint の設定 | `eslint.config.{js,mjs,cjs,ts,mts,cts}`（[flat config](https://eslint.org/docs/latest/use/configure/configuration-files)） | 一番上の設定のディレクトリで `eslint . --max-warnings 0`。下の設定は、ESLint v10 がファイルごとに最も近い設定を探して使う |
| Prettier の設定 | `.prettierrc*`・`prettier.config.*`（[Prettier の設定ファイル](https://prettier.io/docs/configuration)） | 一番上の設定のディレクトリで `prettier --check .` |
| unit テスト | `vitest.config.{js,mjs,cjs,ts,mts,cts}` と、その設定が選ぶテスト | 設定ごとに、そのディレクトリで `vitest run`（全件） |
| integration テスト | `vitest.integration.config.*` と、その設定が選ぶテスト | PR が変えたファイル（消したファイルを含む）を [`vitest related`](https://vitest.dev/guide/cli#vitest-related) に渡し、それを import でたどるテストだけを走らせる |
| 受け入れテスト | `vitest.acceptance.config.*` か `playwright.config.*` と、その設定が選ぶテスト | PR で追加・変更した受け入れテストのファイル自身だけを走らせる |

道具は、導入先が lockfile で入れたものを `pnpm exec` か `npx --no-install` で呼ぶ。設定があるのに道具が入っていなければ、その検査は失敗する。

- 型検査は `tsconfig.json` ごとに走らせる。`tsconfig.build.json` などほかの名前の設定は使わない。`tsconfig.json` が `files: []` と `references` だけを持つ形でも、各パッケージの `tsconfig.json` は別に検査する。
- Vitest の設定は、ディレクトリをまたいで引き継がないので、設定ごとに走らせる。ルートの設定で `projects` を使ってパッケージのテストもまとめるときは、パッケージに `vitest.config.*` を置かない（同じテストが 2 回走る）。
- integration テストと受け入れテストを動かすのに要るもの（データベースのコンテナ、サーバーの起動）は、テストの設定の中で用意する（Vitest の [`globalSetup`](https://vitest.dev/config/globalsetup)、Playwright の [`webServer`](https://playwright.dev/docs/test-webserver)、Testcontainers など）。workflow は、Docker が入った `ubuntu-latest` で走らせるだけで、ほかに何も起動しない。
- Playwright のブラウザは、走らせる受け入れテストがあるときだけ `playwright install --with-deps` で入れる。

### 走らせ方と時間の上限

ジョブは、全件を走らせる区分と、PR の変更から選ぶ区分に分け、並行に走らせる。

1. `typescript-all`（20 分）: matrix で、`static`（型検査・lint・整形の確認）と `unit`（unit テストの全件）を別のランナーで走らせる。
2. `typescript-changed`（45 分）: integration テストと受け入れテスト。`detect` が、integration テストか受け入れテストの設定があり、PR に変更があると判定したときだけ起動する。

integration テストは、PR が変えたファイルを import でたどるテストを Vitest が選ぶ。消したファイルを import していたテストも選ぶので、実装を消してテストが壊れた PR でも走る（[#78](https://github.com/spikestudio/github-reusable-workflows/issues/78)）。`package.json` や `vitest.config.*` を変えた PR では、Vitest の [`forceRerunTriggers`](https://vitest.dev/config/forcereruntriggers) の既定で、その設定の integration テストを全件走らせる。依存の更新のように全件を選ぶ PR に合わせて、`typescript-changed` の上限を長くしている（helix-saas の CI で、integration の各ジョブの時間の合計が約 23 分だった。presubmit のジョブでは測っていない）。

受け入れテストは重いので、PR で追加・変更した受け入れテストのファイル自身だけを走らせる（devflow#1 の US-1-presubmit）。ほかの受け入れテストは、main へのマージの後の検査（post-submit。[#74](https://github.com/spikestudio/github-reusable-workflows/issues/74)）で走らせる。

1 つの検査が落ちても、同じジョブの残りの検査を走らせ、落ちた検査をまとめて報告する。打ち切られたジョブと落ちたジョブは成功にならず、`presubmit-required` が失敗してマージを止める。上限に届く導入先は、テストを速くするか、分ける。

依存のパッケージの置き場は、actions/setup-node が lockfile の hash をキーにしてキャッシュする。presubmit の時間（p90 で 5 分以内）の計測、Turborepo などのキャッシュでの省略、失敗したテストの再実行、検査を緩める変更の検出は、この workflow ではまだ扱っていない（[#74](https://github.com/spikestudio/github-reusable-workflows/issues/74)）。

### workflow_call で呼ぶとき

組織の ruleset が届かない導入先は、PR（`pull_request`）か merge group（`merge_group`）のイベントの workflow から呼ぶ。呼ぶジョブには `contents: read` が要る。それ以外のイベントから呼ぶときは、`base` と `head` に 40 桁の commit SHA を両方渡す。

```yaml
on: pull_request
jobs:
  presubmit:
    permissions:
      contents: read
    uses: <ミラーの組織>/github-reusable-workflows/.github/workflows/required-presubmit.yml@<SHA> # vN
```

## Renovate で依存を更新する

組織ごとに、Renovate 用の GitHub App を 1 つと、`reusable-renovate.yml` を定期実行で呼ぶ workflow を 1 つ置く。組織の運用担当者が定期実行の workflow で `default-preset` を渡さないとき、Renovate は、App が入っていて `renovate.json` があるリポジトリだけで、依存の更新の PR を作る。`default-preset` を渡すと、`renovate.json` が無いリポジトリでも、その共通の設定で PR を作る。どちらの場合も、`repositories` を渡さずに App が入っているリポジトリから対象を選ぶときは、アーカイブしたリポジトリと fork を除く。Renovate は OSS 版（AGPL-3.0）を GitHub Actions の中で動かすので、契約は要らず、コードを外部のサービスに読ませない。

### 各リポジトリに置くもの

`default-preset` を渡す組織では、各リポジトリに何も置かなくてよい。設定を変えたいリポジトリの開発者は、既定のブランチに `renovate.json` を置く。Renovate は `default-preset` の共通の設定を土台にして、その上に `renovate.json` を重ね、同じ項目では `renovate.json` の値を使う（`packageRules` は足し合わせる）。Renovate を止めたいリポジトリには `{"enabled": false}` を置く。

`default-preset` を渡さない組織では、`renovate.json` に、共通の設定を `extends` で書く。版は `vN` のタグで固定する（`renovate/default.json` が入ったリリースの `vN` 以降）。顧客の組織では `spikestudio` をミラーの組織に替える。

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["github>spikestudio/github-reusable-workflows//renovate/default#vN"]
}
```

共通の設定が決めること:

- patch・minor・digest の更新は 1 つの PR（`non-major`）にまとめ、必須チェックが通れば自動でマージする。major は、開発者が Dependency Dashboard（Renovate が各リポジトリに作る Issue）でチェックを入れたものだけ PR になり、人がレビューしてマージする。全リポジトリで一度に出すと数が多すぎるため（spikestudio の 130 リポジトリの dry-run で、major だけで 1,149 件の PR を作る見込みだった）。
- 公開から 7 日経った版だけを使う。必須の lockfile-age（npm の公開から 7 日経たない版を止める検査）と揃えている。npm と pnpm では、lock file を作り直すときに入る推移的な依存（直接は書いていない依存）にも、パッケージマネージャーに 7 日を渡す（Renovate の実験的な設定 `minimumReleaseAgePackageManagerSync`。pnpm は `minimum-release-age` に対応した版で効く）。効かなかったときも、lockfile-age が PR を止める。
- 公開時刻が分からない更新（Docker のイメージの digest など）は、待たずに出す。npm だけは、公開時刻が分からない版を使わない。
- Dependabot alert（脆弱性の通知）を読み、直す版があれば、待たずに（major でも Dependency Dashboard での選択を待たずに）セキュリティ更新の PR を作って自動でマージする。`pnpm-lock.yaml` を変える修正で、直す版が npm の公開から 7 日経っていなければ、lockfile-age がその PR を止めるので、人が判断する。
- Renovate がセキュリティ更新の PR で上げるのは、`package.json` などに書いた依存だけである。lockfile にしか無い推移的な依存（直接は書いていない依存）の alert は、この PR では直らない。そのため npm と pnpm の lockfile は、週に 1 回（月曜の午前 4 時（日本時間）まで）作り直して（`lockFileMaintenance`）、自動でマージする。作り直しでも、Renovate は npm に `--before`（7 日前の日時）を、pnpm に公開から 7 日を渡す（pnpm は v10.16.0 以降で効き、それより古い版は無視する）。pnpm で効かなかったときも、lockfile-age が PR を止める。親の依存が版を固定していて、作り直しでも直らない alert は、開発者が親の依存を上げて直す。
- yarn の lockfile は作り直さない。yarn 1 には公開から 7 日待つ設定が無く、lockfile-age も `yarn.lock` を検査しないため。
- `renovate.json` の `#vN` と、`uses:` で呼ぶこのリポジトリの workflow の版は、Renovate が上げて自動でマージする。

### HashiCorp 社の依存の更新を一時停止する

Renovate は、Terraform と OpenTofu の定義から抽出した HashiCorp 社の provider と module の更新を止める。Terragrunt の `terraform.source` から抽出した HashiCorp 社の module も対象になる。

Renovate は、Docker Hub と Amazon ECR Public にある HashiCorp 社のイメージも更新しない。GitHub の `hashicorp` 組織で配る Actions、タグ、CLI などのリリースとその添付ファイル、同社の Go module と Helm chart、および CDK for Terraform の npm パッケージも対象になる。Helm chart は `helm.releases.hashicorp.com` の registry で照合する。

Dependabot alert があっても、Renovate は対象の依存の更新 PR を作らない。各リポジトリで `vulnerabilityAlerts.enabled: true` を明示すると、Renovate は alert の対象に `force` を適用し、共通設定の `enabled: false` を上書きする。停止を適用するリポジトリでは、この指定を外す。

停止は、この共通設定を含む `vN` をリリースし、`renovate-runner` の `default-preset` と、各リポジトリの `renovate.json` の `extends` で使っている該当の ref を切り替えたあとに効く。GitHub ですでに自動マージを予約した対象の PR があれば、運用担当者は予約を取り消す。

HashiCorp 社が署名鍵の入れ替えを完了し、リリースの安全性を確認したと公式に発表したあとで、運用担当者は停止の設定を外す。[HCSEC-2026-64](https://discuss.hashicorp.com/t/hcsec-2026-64-security-update-regarding-hashicorp-ci-systems/78844)

### 各リポジトリの GitHub 設定

- Dependabot の PR は止め、alert は残す。`.github/dependabot.yml` を消し、リポジトリの設定の **Dependabot security updates** を無効にする（**Dependabot alerts** は有効のまま）。security updates を有効にしたままだと、同じ alert に Renovate と Dependabot の両方が PR を作る。spikestudio では、リポジトリの設定は corporate-iac が持つ。
- リポジトリの設定の **Allow auto-merge** を有効にする。レビューが要らないリポジトリでは、Renovate が予約した自動マージで、必須チェックが通った時点で GitHub がマージする。

### レビューが必須のリポジトリ

承認の規則と必須チェックの規則を別々の ruleset に分け、承認の規則の ruleset だけで、Renovate の App を bypass にする（`actor_type: Integration`、`bypass_mode: pull_request`）。必須チェックの ruleset には bypass を置かない。

- Renovate が API でするマージはレビュー無しで通り、必須チェックが失敗していれば止まる。試験用のリポジトリ（spikestudio/security-baseline-test）で確かめた（spikestudio/github-reusable-workflows#24）。
- GitHub の自動マージは bypass を使わないので、予約してもレビューを待つ。マージは、チェックが通った後の次の Renovate の実行のときになる。
- マージキューとの組み合わせは確かめていない。マージキューは API でのマージを受け付けないので、bypass で承認を飛ばす方法は使えない見込み。

### 定期実行の workflow（組織に 1 つ）

```yaml
name: renovate
on:
  schedule:
    - cron: "17 * * * *"
  workflow_dispatch:
# PR を作る実行を重ねない。前の実行が終わるまで次の実行は待ち、待っている実行は、さらに次の実行が来ると取り消される。
concurrency:
  group: renovate
  cancel-in-progress: false
permissions: {}
jobs:
  renovate:
    permissions:
      contents: read
      issues: read
      pull-requests: read
    uses: spikestudio/github-reusable-workflows/.github/workflows/reusable-renovate.yml@<SHA> # vN
    with:
      environment: renovate
      app-client-id: ${{ vars.RENOVATE_APP_CLIENT_ID }}
      # 任意。renovate.json が無いリポジトリにも、この共通の設定を当てる
      default-preset: github>spikestudio/github-reusable-workflows//renovate/default#vN
    secrets:
      app-private-key: ${{ secrets.RENOVATE_APP_PRIVATE_KEY }}
```

- レビューが必須のリポジトリでは、Renovate が実行のたびにマージを試すので、実行の間隔がマージまでの時間の目安になる。1 回の実行でマージするのは、マージ先のブランチごとに 1 件までなので、PR が複数そろうと、後のものは次の実行以降になる。
- `default-preset` を渡すと、App が入っているリポジトリは、`renovate.json` が無くても対象になる。App を組織の全リポジトリに入れれば、新しく作ったリポジトリも、次の実行から対象になる。共通の設定は、各リポジトリを処理するときに App のトークンで読むので、private のリポジトリに置いてよい。`renovate.json` の `#vN` と違い、この版は Renovate が上げないので、定期実行の workflow で上げる。
- 各ジョブは、Renovate を動かす前に、Actions の実行環境から使わないツール（.NET・Android SDK など）を消してディスクを空ける。Renovate は、処理中のリポジトリの clone に加え、lock file を作り直すためのツールとパッケージのキャッシュをリポジトリをまたいで残すので、既定の空きでは足りなくなった。
- 各ジョブの Renovate は、起動時に `default-preset` を読んで確かめる。読めない（版の書き間違い、App が共通の設定のリポジトリに入っていない）と、そのジョブはリポジトリを 1 つも処理せずに失敗する。`default-preset` は `#vN` などの版まで書く。
- App のトークンは発行から 1 時間で切れるので、workflow は対象のリポジトリを `repositories-per-job`（既定 10）ずつのジョブに分け、ジョブごとにトークンを作る。ジョブは同時に 3 つまで走り、1 つのジョブの制限時間は 60 分。20 リポジトリずつでは、spikestudio の最初の実行で 35〜60 分かかった。ジョブが 60 分を超えるなら `repositories-per-job` を減らす。ジョブは 256 個までなので、対象が 2,560 を超える組織では `repositories-per-job` を増やす。実行全体はリポジトリの数に比例して長くなるので、定期実行の間隔は 1 回の実行より長くする。実行が重ならないよう、呼ぶ側の workflow の最上位に `concurrency` を置く（上の例）。
- `repositories`（`owner/name` のカンマ区切り）を渡すと、そのリポジトリだけを対象にする。省くと、App が入っているリポジトリをすべて調べる。どちらの場合も、App のトークンは組織全体に効く形で作る。各リポジトリが `extends` で読む共通の設定を、別の private のリポジトリから読むため。そのため、`repositories` を渡しても、Renovate は対象でないリポジトリにも書けるトークンを持つ。
- 各リポジトリの設定が壊れていても（そのリポジトリの `renovate.json` が `extends` で読む共通の設定を読めないときを含む）、実行は成功で終わる。Renovate は、そのリポジトリに「Action Required: Fix Renovate Configuration」の Issue を立て、そのリポジトリの PR を作らない。
- `dry-run`（`extract`・`lookup`・`full`）を渡すと、PR を作らずに結果をログに出す。App の鍵を渡さないときは `dry-run` が必須で、呼び出し元のリポジトリを `GITHUB_TOKEN` で読むだけになる。`GITHUB_TOKEN` でした変更ではマージ後の workflow が動かないので、PR を作らせない。
- 呼ぶジョブの権限（`contents`・`issues`・`pull-requests` の read）は、App の鍵を渡さない dry-run で `GITHUB_TOKEN` が使う。呼ばれた workflow は呼ぶ側より強い権限を持てないので、鍵を渡すときも与える。
- 動くのは github.com の組織だけ。GitHub Enterprise Server（`RENOVATE_ENDPOINT`）とデータの所在地を指定する GHE.com は扱っていない。

App には、次の権限を与える（Renovate が GitHub App に求める権限）。workflow は、トークンをこの権限だけに絞って作るので、どれかが欠けているとトークンを作れずに失敗する。

| 権限 | 読み書き |
| --- | --- |
| Checks・Contents・Issues・Pull requests・Commit statuses・Workflows | Read and write |
| Administration・Dependabot alerts・Members・Metadata | Read-only |

App の秘密鍵は、呼び出し元のリポジトリの environment（例: `renovate`）の secret（例: `RENOVATE_APP_PRIVATE_KEY`）に置き、その environment を main のブランチだけで使えるようにする。リポジトリの secret に置くと、write の人が main 以外のブランチに workflow を置いて鍵を読めるため。呼ぶジョブには `environment:` を書けないので、`environment` の入力で渡す。`app-client-id` は呼ぶ側で評価するので、environment の変数は使えない。リポジトリの変数か、workflow に直接書く（秘密ではない）。共通の設定を private のリポジトリ（spikestudio では github-reusable-workflows）から読む組織では、そのリポジトリにも App を入れる。この鍵で、App が入っているすべてのリポジトリにコードを書けるので、呼び出し元のリポジトリに write 権限を持つ人と、その workflow を変えられる人を絞る。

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
- 版の更新は、Renovate を使う組織では Renovate が、使わない組織では Dependabot がする。どちらも SHA と行末の `vN` を一緒に書き換える。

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
