"""データ準備のコマンド。

例:
    uv run dbr-pipeline build --area doo                 # タイル分割 → data/doo/tiled
    uv run dbr-pipeline build --area sapporo-3km --flat  # 1 ファイル → data/sapporo-3km/flat
"""

import argparse
import time
from pathlib import Path

from dbr_pipeline import evaluate, graph, tiles
from dbr_pipeline.db import connect
from dbr_pipeline.overture import DEFAULT_RELEASE, BBox, extract_segments

# よく使う範囲。bbox は xmin,ymin,xmax,ymax（経度・緯度）
AREAS = {
    # 札幌駅を中心とした約 3km 四方
    "sapporo-3km": "141.332,43.055,141.369,43.082",
    # 札幌駅を中心とした約 120km 四方（道央）
    "doo": "140.61,42.52,142.09,43.60",
    # 北海道全域
    "hokkaido": "139.3,41.3,146.0,45.6",
}

ROOT = Path(__file__).resolve().parents[3]
CACHE_DIR = ROOT / "pipeline" / "cache"
OUT_DIR = ROOT / "web" / "static" / "data"


def build(
    area: str, bbox: BBox, release: str, refresh: bool, flat: bool, options: tiles.TileOptions
) -> None:
    con = connect()
    started = time.perf_counter()

    segments_path = CACHE_DIR / release / f"{area}-segments.parquet"
    if refresh or not segments_path.exists():
        print(f"Overture {release} から segment を取得します（{bbox}）")
        n = extract_segments(con, bbox, segments_path, release)
        print(f"  segment: {n:,} 件 → {segments_path}")
    else:
        print(f"取得済みの segment を使います: {segments_path}")

    graph.build_graph(con, f"SELECT * FROM read_parquet('{segments_path}')")
    n_edges, n_nodes = con.execute(
        "SELECT (SELECT count(*) FROM edges), (SELECT count(*) FROM nodes)"
    ).fetchone()
    print(f"グラフ: エッジ {n_edges:,} 本、ノード {n_nodes:,} 個")

    removed, n_components = graph.keep_largest_component(con)
    print(f"連結成分 {n_components:,} 個のうち最大のものだけ残し、エッジ {removed:,} 本を削除")

    if flat:
        out_dir = OUT_DIR / area / "flat"
        sizes = graph.export(con, out_dir)
        for name, size in sizes.items():
            print(f"  {name}: {mb(size)}")
    else:
        out_dir = OUT_DIR / area / "tiled"
        st = tiles.export_tiled(
            con, out_dir, area=area, bbox=bbox, release=release, options=options
        )
        print(f"  主要道路: エッジ {st.major_edges:,} 本、{mb(st.major_bytes)}")
        print(f"    座標: タイル {st.major_coords_tiles:,} 枚、{mb(st.major_coords_bytes)}")
        print(
            f"  細かい道路: エッジ {st.detail_edges:,} 本、タイル {st.detail_tiles:,} 枚、"
            f"{mb(st.detail_bytes)}（最大のタイル {st.max_tile_bytes / 1024:.0f} KB）"
        )
        print(f"    座標: {mb(st.detail_coords_bytes)}")
    print(f"完了（{time.perf_counter() - started:.1f} 秒）→ {out_dir}")


def mb(size: int) -> str:
    return f"{size / 1024 / 1024:.2f} MB"


def main() -> None:
    parser = argparse.ArgumentParser(prog="dbr-pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="Overture から経路探索用の Parquet を作る")
    p_build.add_argument("--area", required=True, help=f"範囲の名前（既定: {', '.join(AREAS)}）")
    p_build.add_argument(
        "--bbox", help="範囲（xmin,ymin,xmax,ymax）。--area が既定の名前なら省略可"
    )
    p_build.add_argument("--release", default=DEFAULT_RELEASE, help="Overture のリリース")
    p_build.add_argument("--refresh", action="store_true", help="segment を取得し直す")
    p_build.add_argument("--flat", action="store_true", help="タイルに分けず 1 ファイルで書き出す")
    default = tiles.TileOptions()
    p_build.add_argument("--min-zoom", type=int, default=default.min_zoom)
    p_build.add_argument("--max-zoom", type=int, default=default.max_zoom)
    p_build.add_argument(
        "--max-edges", type=int, default=default.max_edges, help="1 タイルのエッジ数の上限"
    )

    p_eval = sub.add_parser("evaluate", help="タイル方式の精度と読み込み量を確かめる")
    p_eval.add_argument("--area", required=True)
    p_eval.add_argument("--radius", type=float, default=2000, help="周辺タイルの半径（m）")

    args = parser.parse_args()
    if args.command == "evaluate":
        results = evaluate.evaluate(connect(), OUT_DIR / args.area / "tiled", args.radius)
        evaluate.print_table(results)
    if args.command == "build":
        bbox_text = args.bbox or AREAS.get(args.area)
        if bbox_text is None:
            parser.error(f"--area {args.area} は既定の範囲にないので --bbox を指定する")
        options = tiles.TileOptions(
            min_zoom=args.min_zoom, max_zoom=args.max_zoom, max_edges=args.max_edges
        )
        build(args.area, BBox.parse(bbox_text), args.release, args.refresh, args.flat, options)


if __name__ == "__main__":
    main()
