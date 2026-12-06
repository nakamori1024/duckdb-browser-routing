"""データ準備のコマンド。

例: uv run dbr-pipeline build --area sapporo-3km
"""

import argparse
import time
from pathlib import Path

from dbr_pipeline import graph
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


def build(area: str, bbox: BBox, release: str, refresh: bool) -> None:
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

    sizes = graph.export(con, OUT_DIR / area)
    for name, size in sizes.items():
        print(f"  {name}: {size / 1024 / 1024:.2f} MB")
    print(f"完了（{time.perf_counter() - started:.1f} 秒）→ {OUT_DIR / area}")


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

    args = parser.parse_args()
    if args.command == "build":
        bbox_text = args.bbox or AREAS.get(args.area)
        if bbox_text is None:
            parser.error(f"--area {args.area} は既定の範囲にないので --bbox を指定する")
        build(args.area, BBox.parse(bbox_text), args.release, args.refresh)


if __name__ == "__main__":
    main()
