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

`required-terraform-lock.yml` は、PR の分岐点からの差分を読み、次の 2 つを止める。PR が変えないファイルと、既定のブランチに既にある状態は問わない。

- PR がコマンドを書くファイルに `terraform`、`tofu`、`terragrunt` の `init -upgrade` を足すと止める。`\` で続けた行、`$( )` と `` ` ` `` の中、`sh -c` と `bash -c` に渡す文字列、`TF_CLI_ARGS` か `TF_CLI_ARGS_init` で渡す `-upgrade` も読む。`$GITHUB_ENV` に書く `TF_CLI_ARGS_init=-upgrade` も、後のステップの環境変数になるので止める。コメント、`echo` と `printf` の引数、引用符で囲んだ文字列、`cat` などに渡す heredoc の中身は読まない。比較元の同じファイルに同じコマンドがあれば、PR がそのまま残していても通る。名前を変えたファイルは、変える前のファイルと比べる。別のファイルへ移したコマンドは、移した先で足したものとして止める。
- PR が `.tf` か `.tf.json` を足すか変えたディレクトリと、`.terraform.lock.hcl` を消すか変えたディレクトリについて、使える `.terraform.lock.hcl` の無い root module を止める。使える lockfile とは、通常のファイルで、最上位に `provider "..." { }` を 1 つ以上書いたものを指す。空のファイル、コメントだけのファイル、symlink、ディレクトリは、無いものとみなす。

コマンドを読むファイルは次のとおり。

- workflow は `.github/workflows/` の `*.yml` と `*.yaml` を読み、ステップの `run` と、workflow、ジョブ、`container`、ステップの `env` を見る。
- composite action は、どのディレクトリに置いた `action.yml` と `action.yaml` も読み、ステップの `run` と `env` を見る。
- シェルスクリプトは `*.sh` と `*.bash` を読む。
- Task は `Taskfile.yml`、`Taskfile.yaml`、`taskfile.yml`、`taskfile.yaml` を読み、最上位と task の `env`、task の `cmd`、`cmds`（`defer` を含む）、`preconditions` の `sh` を見る。
- mise は `mise.toml`、`.mise.toml`、`.mise/config.toml`、`mise/config.toml`、`.config/mise.toml`、`.config/mise/config.toml` を読み、`[env]` と task の `env` と `run` を見る。`.mise/tasks/`、`mise/tasks/`、`.config/mise/tasks/`、`mise-tasks/`、`.mise-tasks/` の下のファイルは、シェルスクリプトとして読む。

Makefile と justfile は読まない。構文を読めない workflow、Task、mise の設定ファイルは、どのツールもコマンドを動かせないので、コマンドの無いファイルとみなす。

root module かどうかは、変えたディレクトリごとに head の状態で決める。使える `.terraform.lock.hcl` があるディレクトリは、`.tf` を読まずに通す。無いディレクトリでは、PR が変えていないものも含めて、そのディレクトリの直下の `.tf` と `.tf.json` をすべて読む。どれかが `terraform` block に `backend` か `cloud` を書いていれば root module とみなして止める。構文を読めない `.tf` があるときは、root module かを決められないので止める。symlink の `.tf` は読まない。

止まったときは、次のように直す。

- `init -upgrade` を外す。provider の版を上げるときは、手元で `terraform init -upgrade` を実行し、`.terraform.lock.hcl` の変更を PR に入れる。CI の runner と開発者の手元で OS が違うなら、`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64` で両方の hash を入れる。
- root module のディレクトリで `terraform init` を実行し、できた `.terraform.lock.hcl` をコミットする。

次のディレクトリは root module とみなさない。

- `backend` も `cloud` も書いていないディレクトリは除く。Terraform は lockfile を、init を実行した root module のディレクトリでだけ読む。`provider` を書いた child module を、別の root module から `source` で呼ぶリポジトリもあるので、`provider` だけでは root module と決めない。そのため、`backend` を書かずに local の state で動かす root module も、この検査では止まらない。child module を変えた PR で、その module を呼ぶ root module はたどらない。
- Terragrunt の unit（`terragrunt.hcl` を置いたディレクトリ）は除く。`.terraform.lock.hcl` を unit の隣に置くか、`source` で呼ぶ module の側に置くかはリポジトリで違い、`include` と `source` を評価しないと決められないためだ。`source` で呼ぶ module に `backend` を書いていれば、その module のディレクトリを root module として扱い、そこに `.terraform.lock.hcl` を求める。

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
- lock file の作り直し（`lockFileMaintenance`）はしない。推移的な依存（直接は書いていない依存）を最新にするので、待つ期間が効かない。
- `renovate.json` の `#vN` と、`uses:` で呼ぶこのリポジトリの workflow の版は、Renovate が上げて自動でマージする。

### HashiCorp 社の依存の更新を一時停止する

Renovate は、Terraform と OpenTofu の定義から抽出した HashiCorp 社の provider と module の更新を止める。Terragrunt の `terraform.source` から抽出した HashiCorp 社の module も対象になる。

Renovate は、Docker Hub と Amazon ECR Public にある HashiCorp 社のイメージも更新しない。GitHub の `hashicorp` 組織で配る Actions、タグ、CLI などのリリースとその添付ファイル、同社の Go module と Helm chart、および CDK for Terraform の npm パッケージも対象になる。Helm chart は `helm.releases.hashicorp.com` の registry で照合する。

Dependabot alert があっても、Renovate は対象の依存の更新 PR を作らない。各リポジトリで `vulnerabilityAlerts.enabled: true` を明示すると、Renovate は alert の対象に `force` を適用し、共通設定の `enabled: false` を上書きする。停止を適用するリポジトリでは、この指定を外す。

停止は、この共通設定を含む `vN` をリリースし、`renovate-runner` の `default-preset` と、各リポジトリの `renovate.json` の `extends` で使っている該当の ref を切り替えたあとに効く。GitHub ですでに自動マージを予約した対象の PR があれば、運用担当者は予約を取り消す。

HashiCorp 社が署名鍵の入れ替えを完了し、リリースの安全性を確認したと公式に発表したあとで、運用担当者は停止の設定を外す。[HCSEC-2026-64](https://discuss.hashicorp.com/t/hcsec-2026-64-security-update-regarding-hashicorp-ci-systems/78844)

### 各リポジトリの GitHub 設定

- Dependabot の更新の PR は止め、alert は残す。`.github/dependabot.yml` の `updates` を消し、リポジトリの設定の **Dependabot security updates** を無効にする（**Dependabot alerts** は有効のまま）。spikestudio では、リポジトリの設定は corporate-iac が持つ。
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
