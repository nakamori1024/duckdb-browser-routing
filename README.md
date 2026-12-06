# duckdb-browser-routing

サーバーの計算処理を持たず、ブラウザ上の [DuckDB-WASM](https://github.com/duckdb/duckdb-wasm) と、DuckDB のコミュニティ拡張 [duckrouting](https://duckdb.org/community_extensions/extensions/duckrouting) で経路探索をする試みです。道路データには [Overture Maps](https://overturemaps.org) を使います。

最終的には、静的ホスティングだけで北海道全域の経路探索ができることを目指しています。進め方は [docs/plan.md](docs/plan.md) を参照してください。

## 構成

```
pipeline/   Overture から経路探索用の Parquet を作る（Python + DuckDB）
web/        ブラウザで経路を探索して地図に表示する（SvelteKit + DuckDB-WASM + MapLibre）
worker/     公開用。R2 に置いたサイトと道路データを返す Cloudflare Worker と、アップロードのスクリプト
docs/       計画と検証のメモ
```

## 必要なもの

- Node.js 26（`.node-version`）と pnpm 12
- Python 3.15 と [uv](https://docs.astral.sh/uv/)

## 動かし方

### 1. 道路データを作る

```bash
cd pipeline
uv sync
uv run dbr-pipeline build --area hokkaido             # 北海道全域（画面が使う）
uv run dbr-pipeline build --area doo                  # 道央だけ
uv run dbr-pipeline build --area sapporo-3km --flat   # タイルに分けない 1 ファイル（段階1）
```

S3 上の Overture から指定範囲の車道を取り出し、ノードとエッジの形に組み直して `web/static/data/<範囲>/` に Parquet を書き出します。範囲は `--area` の既定の名前（`sapporo-3km`、`doo`、`hokkaido`）か、`--bbox xmin,ymin,xmax,ymax` で指定します。取り出した道路は `pipeline/cache/` に保存し、2 回目以降は使い回します。

- `--flat`: 1 つのファイルに書き出します（`<範囲>/flat/`）
- 既定: 主要道路と、細かい道路を四分木で分けたタイルに書き出します（`<範囲>/tiled/`）。構成は [docs/notes/02-tiling.md](docs/notes/02-tiling.md) を参照してください

タイル方式で階層型の探索をしたときの精度と読み込み量は、次のコマンドで確かめられます。

```bash
uv run dbr-pipeline evaluate --area doo --radius 1000
```

### 2. ブラウザで開く

```bash
cd web
pnpm install
pnpm dev
```

地図上で出発地と目的地を順にクリックすると、最短経路が表示されます。

### 3. 公開する（Cloudflare Workers + R2）

サイト（DuckDB-WASM の wasm を含む）と道路データを R2 のバケットに置き、`workers.dev` のアドレスで動かす Worker が R2 のファイルを返します。独自ドメインは要りません。構成の理由は [docs/plan.md](docs/plan.md) の「配信先」を参照してください。

最初に一度だけ、Cloudflare のアカウントで次を用意します。

1. R2 を有効にし、バケット `hokkaido-overture-road` を作る（別の名前にするときは `worker/wrangler.jsonc` の `bucket_name` と、`worker/.env` の `R2_BUCKET` を変える）
2. R2 の API トークンを作る（権限は、そのバケットの「オブジェクト読み取りと書き込み」）。`worker/.env.example` を `worker/.env` にコピーして、アカウント ID・アクセスキー ID・シークレットを書く
3. Worker をデプロイするための API トークンを作る（テンプレート「Cloudflare Workers を編集」）。`worker/.env` に `CLOUDFLARE_API_TOKEN` と `CLOUDFLARE_ACCOUNT_ID` を書く。`cd worker && pnpm install && pnpm run whoami` で、デプロイ先のアカウントを確かめられる
   - ブラウザのログイン（`wrangler login`）を使わないので、ブラウザで別の Cloudflare アカウントにログインしていても、間違えてそちらにデプロイすることがない

公開する手順は次のとおりです。

```bash
cd web && pnpm build              # サイトをビルドする（web/build/）
cd ../worker
pnpm upload --prune               # サイトと道路データを R2 に送り、古いファイルを消す
pnpm run deploy                   # Worker をデプロイする（初回と、Worker を変えたときだけ）
```

`pnpm upload` は、中身が変わったファイルだけを送ります。`--area` で送る範囲（既定は `hokkaido`）、`--dry-run` で送らずに件数だけを確かめられます。

ローカルで確かめるときは、`pnpm upload --local` で wrangler のローカルの R2 に送ってから `pnpm dev` を実行します（認証情報は要りません）。

## バージョンについて

`@duckdb/duckdb-wasm` は `1.33.1-dev65.0`（中身は DuckDB 1.5.6）に固定しています。より新しい開発版は中身が DuckDB 2.0 の開発版で、duckrouting の WASM 版のビルドがなく読み込めません。データ準備側の DuckDB も 1.5.6 に揃えています。

## データの出典

道路データ: © [Overture Maps Foundation](https://overturemaps.org)。Overture の transportation テーマは OpenStreetMap などを元にしており、[ODbL](https://opendatacommons.org/licenses/odbl/) で提供されています（© OpenStreetMap contributors）。

背景地図: [OpenFreeMap](https://openfreemap.org)（© OpenMapTiles、© OpenStreetMap contributors）。`web/.env` の `VITE_MAP_STYLE` で別のスタイルに変えられます。

## ライセンス

コードは [MIT License](LICENSE) です。道路データ・背景地図には、上の「データの出典」のライセンスが適用されます。
