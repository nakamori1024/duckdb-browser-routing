# duckdb-browser-routing

サーバーの計算処理を持たず、ブラウザ上の [DuckDB-WASM](https://github.com/duckdb/duckdb-wasm) と、DuckDB のコミュニティ拡張 [duckrouting](https://duckdb.org/community_extensions/extensions/duckrouting) で経路探索をする試みです。道路データには [Overture Maps](https://overturemaps.org) を使います。

最終的には、静的ホスティングだけで北海道全域の経路探索ができることを目指しています。進め方は [docs/plan.md](docs/plan.md) を参照してください。

## 構成

```
pipeline/   Overture から経路探索用の Parquet を作る（Python + DuckDB）
web/        ブラウザで経路を探索して地図に表示する（SvelteKit + DuckDB-WASM + MapLibre）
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
uv run dbr-pipeline build --area sapporo-3km
```

S3 上の Overture から指定範囲の車道を取り出し、ノードとエッジの形に組み直して `web/static/data/<範囲>/` に Parquet を書き出します。範囲は `--area` の既定の名前（`sapporo-3km`、`doo`、`hokkaido`）か、`--bbox xmin,ymin,xmax,ymax` で指定します。

### 2. ブラウザで開く

```bash
cd web
pnpm install
pnpm dev
```

地図上で出発地と目的地を順にクリックすると、最短経路が表示されます。

## バージョンについて

`@duckdb/duckdb-wasm` は `1.33.1-dev65.0`（中身は DuckDB 1.5.6）に固定しています。より新しい開発版は中身が DuckDB 2.0 の開発版で、duckrouting の WASM 版のビルドがなく読み込めません。データ準備側の DuckDB も 1.5.6 に揃えています。

## データの出典

道路データ: © [Overture Maps Foundation](https://overturemaps.org)。Overture の transportation テーマは OpenStreetMap などを元にしており、[ODbL](https://opendatacommons.org/licenses/odbl/) で提供されています（© OpenStreetMap contributors）。

背景地図: [OpenFreeMap](https://openfreemap.org)（© OpenMapTiles、© OpenStreetMap contributors）。`web/.env` の `VITE_MAP_STYLE` で別のスタイルに変えられます。
