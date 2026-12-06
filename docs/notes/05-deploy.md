# 段階5: Cloudflare Workers + R2 で公開する

## 構成

```
ブラウザ ──> Worker（duckdb-browser-routing.<サブドメイン>.workers.dev）──> R2 バケット
```

- R2 のバケットに、ビルドしたサイト（`web/build/`、DuckDB-WASM の wasm を含む）と、北海道全域の道路データ（`data/hokkaido/tiled/`）を置く
- Worker は、URL のパスを R2 のキーに変えてファイルを返すだけ（[worker/src/index.ts](../../worker/src/index.ts)）

### この構成にした理由

- **無料枠で賄える**: R2 は保存 10GB/月・読み込み 1,000 万回/月まで無料で、転送量は常に無料。Workers の無料プランは 1 日 10 万リクエスト
- **Pages は使えない**: DuckDB-WASM の wasm が 1 ファイル 34〜40MB あり、Pages（Workers の静的ファイルも同じ）の 1 ファイル 25 MiB の上限を超える
- **独自ドメインなしで公開したい**: R2 の公開用アドレス（r2.dev）は回数制限があり、キャッシュも効かず、`/` で index.html も返せない。workers.dev のアドレスは無料で、Worker で `/` の書き換えやヘッダーの付与ができる

## キャッシュの設計

| ファイル | Cache-Control |
|---|---|
| `_app/immutable/`（ファイル名にハッシュが入ったもの。wasm もここ） | 1 年、immutable |
| `data/<範囲>/tiled/<書き出した日時>/` の道路データ | 1 年、immutable |
| `index.html`、`manifest.json` | no-cache（毎回 ETag で確かめる） |
| その他 | 1 時間 |

道路データを長くキャッシュさせるために、パイプラインの出力を変えた。データを書き出すたびに `tiled/<書き出した日時>/` という新しいディレクトリに書き、`tiled/manifest.json` の `root` からそのディレクトリを指す。データを作り直しても、ブラウザに残っている古いタイルと新しいタイルが混ざらない。

## アップロード

[worker/scripts/upload.ts](../../worker/scripts/upload.ts) で、R2 の S3 互換 API を使って送る。

- 中身の MD5 が R2 の ETag と同じファイルは送らない（2 回目以降は、変わったファイルだけ）
- `--prune` で、今回送らなかった古いファイル（古い日時のデータ、古いハッシュの JS）を消す
- `--local` で、wrangler dev が使うローカルの R2 に送る。`wrangler` の `getPlatformProxy()` でローカルの R2 のバインディングを取得している

ローカルの R2 に 1,643 ファイル・118MB を送るのに 3 秒、2 回目は送るファイルなしで 0.2 秒だった。

## つまずいたところ

- **本番ビルドで MapLibre のワーカーが読み込めない**。MapLibre 6 は自分のワーカー（`maplibre-gl-worker.mjs`）を相対パスで読み込むが、Vite の本番ビルドでバンドルされるとパスがずれる。開発サーバーでは `optimizeDeps.exclude` で動いていたので気づかなかった。`?worker&url` でワーカーを Vite にビルドさせ、`setWorkerUrl()` で渡して直した。地図は表示されず、経路探索だけが成功する（距離は出るが線が出ない）という症状だった
- **`pnpm deploy` は pnpm 自体のコマンド**。package.json の `deploy` スクリプトは `pnpm run deploy` で実行する

## 計測

（Cloudflare に公開してから記入する。確かめること: 起動時間、wasm が圧縮されて配信されるか、スマートフォンでの経路探索）
