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

- **`pnpm whoami` も pnpm 自体のコマンド**（npm レジストリのログイン確認）。`pnpm run whoami` で実行する
- **ブラウザのログイン（`wrangler login`）が別のアカウントに反応する**。ブラウザで別の Cloudflare アカウントにログインしていると、そちらで許可してしまう。個人アカウントで作った API トークンを `worker/.env` に書き、`node --env-file-if-exists=.env` で wrangler に渡すようにした

## 計測（2026-12-06、Mac の Chrome、自宅の回線）

公開 URL: https://duckdb-browser-routing.phoca1024.workers.dev

### アップロード

R2 に 1,644 ファイル・118.8MB を送るのに 45.5 秒。2 回目は送るファイルなしで 0.2 秒（ETag と MD5 の比較が R2 でも効いた）。

### wasm の圧縮

R2 には圧縮せずに置いているが、Cloudflare が配信時に Brotli で圧縮していた（`content-encoding: br`）。DuckDB の wasm は 36.0MB → 7.5MB。curl での取得に 2.9 秒。

### 起動

| 項目 | 初回 | 2 回目（ブラウザのキャッシュあり） |
|---|---|---|
| DuckDB の起動（wasm の取得を含む） | 3,753 ms | 1,535 ms |
| duckrouting の読み込み | 817 ms | 287 ms |
| 主要道路の読み込み（2.4MB） | 2,319 ms | 706 ms |
| 操作できるまで | 約 8.5 秒 | 約 2.8 秒 |

### 経路探索（札幌駅付近 → 白石区、10.13 km）

| 項目 | 結果 |
|---|---|
| 出発地の周りの道路 | 4 ファイル、172 KB、414 ms |
| 目的地の周りの道路 | 6 ファイル、261 KB、502 ms |
| 探索 | 90 ms（エッジ 106,644 本） |
| 経路の座標 | 4 ファイル、178 KB、468 ms |

- 探索そのものはローカルと同じく 100ms 以下。体感の待ち時間は、タイルの取得（1 回のクリックで約 0.5 秒）が大半を占める
- ローカルでは 10〜50ms だったタイルの取得が、400〜500ms になった。workers.dev の Worker から R2 を読むたびに、R2 まで取りに行っているためと考えられる（r2.dev と同じく、独自ドメインなしでは Cloudflare のキャッシュを前段に置けない）。並列に取得しているので、ファイル数が増えても時間はあまり変わらない
- 改善するなら、Worker の Cache API でエッジにキャッシュする（workers.dev で効くかは要確認）、独自ドメインにしてキャッシュを効かせる、などが考えられる
- スマートフォンでの計測はまだ
