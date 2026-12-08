# リリースと展開

配る workflow と action は、整数の `vN` タグで版を固定する。タグは動かさず、消さない。`main` という名前のタグは作らない。

番号は、移してきた security-baseline の `v1`〜`v8` の続きで、`v9` から始める。2 つのリポジトリの間で番号が重ならないので、数字が大きいほど新しい版になる。

## 検査の層

| 層 | いつ | 何を | 止めるか |
| --- | --- | --- | --- |
| PR | PR ごと | `internal-ci`（actionlint・Python・self-test） | `internal-ci-required` が必須 |
| main | main への push と週 1 回 | `internal-ci` と `internal-main`（zizmor） | zizmor は警告だけ |
| リリース前 | `internal-release` の起動時 | `internal-ci` を候補に対してもう一度走らせ、試験用のリポジトリから候補を SHA で呼ぶ | 1 つでも落ちたらタグを付けない |

`internal-main` の週 1 回の実行と手動起動では、オフライン検査に加え、参照先のリポジトリに属さないコミットをオンラインの `impostor-commit` で調べる。指摘は job summary と警告に出し、リリースは止めない。

## リリースの手順

1. main の先頭の commit で `internal-ci` が通っていることを確かめる。
2. Actions の `internal-release` を main で起動する。まず `dry_run` を true のままにして、リリース前の層の試験だけを走らせる。
3. 試験が通ったら、`dry_run` を false にして起動し直す。`release` environment の承認を経て、候補に次の `vN` タグと GitHub Release が付く。
4. 続けて `internal-mirror` が、タグが指す commit を書き換えずに public ミラーへ push し、ミラーにも同じ `vN` の Release を付ける。ミラーの main は早送りだけで進め、食い違っていたら失敗する。

候補は、起動した時点の main の先頭の commit になる。次の場合は、起動しても失敗してタグが付かない。

- main の層（`internal-ci` の push）が通っていない。
- その候補に既に `vN` タグが付いている。
- 試験用のリポジトリの設定（environment `release-canary`）がまだ無い。

ミラーへの push が失敗しても、タグは付いたままになる。原因を直してから、`internal-mirror` を同じタグで手で起動して送り直す。ミラーに同じタグが同じ commit で既にあれば、push を飛ばす。別の commit を指していれば失敗する。過去のタグを送り直すときは、ミラーの main が既にその commit を含んでいれば main を触らず、タグと Release だけを送る。送信は 1 つずつ走る。1 つが走り、1 つが待っている間に 3 つ目を起動すると、待っていた送信は取り消されるので、そのタグを手で送り直す。`internal-release` の `mirror` が取り消されて run が取り消しで終わっても、タグと Release は付いている。`internal-release` を起動し直さず（既にタグがあるので失敗する）、`internal-mirror` をそのタグで手で起動する。

リリースには GitHub の immutable releases を使う。タグを Release に結び付けると、GitHub がそのタグの移動と削除を止める。

## 展開

`ref` を切り替えるのは corporate-iac で、このリポジトリはタグを付けるところまでを受け持つ。

1. 新しいタグを、先に効かせるリポジトリの集まり（corporate-iac が定義する）の `ref` にだけ入れる。
2. そこで数日動かし、誤って止めた PR や壊れた検査が無いことを確かめる。
3. 確かめたら、全体の `ref` を新しいタグにする。

## 戻し方

新しいタグが誤って PR を止めたときは、タグを直したり動かしたりしない。

1. corporate-iac で、影響を受けた範囲の `ref` を前のタグに戻す。
2. このリポジトリで修正の PR を出し、新しい候補を作って次の `vN` を付ける。
3. 次の `vN` を、展開の手順 1 からやり直す。
