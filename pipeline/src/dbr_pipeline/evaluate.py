"""タイル分割したデータで階層型の経路探索をしたときの、精度と読み込み量を確かめる。

ブラウザで予定している処理を再現する:

1. 主要道路（major/edges.parquet）を読み込む
2. 出発地・目的地それぞれの周辺 `radius_m` に重なる細かい道路のタイルを読み込む
3. 読み込んだエッジの中で、出発地・目的地に一番近いノードを探して経路を求める

同じノード間を、全道路を使って探索した結果（最短距離）と比べる。
"""

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

# 比較に使う経路（名前, 出発地, 目的地）。経度・緯度
SAMPLE_ROUTES = [
    ("札幌中心部内", (141.3508, 43.0687), (141.3545, 43.0390)),
    ("札幌駅→新千歳空港", (141.3508, 43.0687), (141.6923, 42.7752)),
    ("札幌北区→岩見沢", (141.3400, 43.1100), (141.7756, 43.1961)),
    ("小樽→苫小牧", (140.9947, 43.1907), (141.6036, 42.6340)),
    ("函館→札幌", (140.7266, 41.7737), (141.3508, 43.0687)),
    ("札幌→釧路", (141.3508, 43.0687), (144.3820, 42.9902)),
    ("旭川→稚内", (142.3650, 43.7631), (141.6775, 45.4161)),
]


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """XYZ タイルの範囲（xmin, ymin, xmax, ymax）を経度・緯度で返す。"""
    n = 2**z

    def lat(yy: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))

    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def tiles_around(manifest: dict, point: tuple[float, float], radius_m: float) -> list[list[int]]:
    """点の周囲 `radius_m` の正方形に重なるタイルを返す。"""
    lon, lat = point
    dy = radius_m / 111_320
    dx = dy / math.cos(math.radians(lat))
    found = []
    for tile in manifest["detail"]:
        xmin, ymin, xmax, ymax = tile_bounds(*tile[:3])
        if xmin <= lon + dx and xmax >= lon - dx and ymin <= lat + dy and ymax >= lat - dy:
            found.append(tile)
    return found


@dataclass
class Evaluation:
    name: str
    tiles: int
    tile_bytes: int
    edges: int
    distance: float | None
    shortest: float | None
    elapsed_ms: float
    full_elapsed_ms: float

    @property
    def diff(self) -> float | None:
        if self.distance is None or not self.shortest:
            return None
        return self.distance / self.shortest - 1


EDGE_COLUMNS = "id, source, target, cost, reverse_cost, x1, y1, x2, y2"


def _nearest_node(con: duckdb.DuckDBPyConnection, table: str, point) -> int:
    lon, lat = point
    k = math.cos(math.radians(lat)) ** 2
    return con.execute(
        f"""SELECT node FROM (
                SELECT source AS node, x1 AS x, y1 AS y FROM {table}
                UNION ALL SELECT target, x2, y2 FROM {table}
            ) ORDER BY (x - ?) ^ 2 * ? + (y - ?) ^ 2 LIMIT 1""",
        [lon, k, lat],
    ).fetchone()[0]


def _route_cost(con: duckdb.DuckDBPyConnection, table: str, a: int, b: int) -> float | None:
    row = con.execute(
        f"""SELECT max(agg_cost) FROM duckrouting_dijkstra(
            'SELECT id, source, target, cost, reverse_cost FROM {table}',
            ?, ?, directed := true)""",
        [a, b],
    ).fetchone()
    return row[0]


def evaluate(con: duckdb.DuckDBPyConnection, tiled_dir: Path, radius_m: float) -> list[Evaluation]:
    # duckrouting は別の接続でエッジのクエリを実行するので、TEMP テーブルは見えない
    manifest = json.loads((tiled_dir / "manifest.json").read_text())
    tiled_dir = tiled_dir / manifest["root"]
    con.execute(
        f"CREATE OR REPLACE TABLE major AS "
        f"SELECT {EDGE_COLUMNS} FROM read_parquet('{tiled_dir / manifest['major']['edges']}')"
    )
    con.execute(
        f"CREATE OR REPLACE TABLE all_edges AS SELECT {EDGE_COLUMNS} FROM major UNION ALL "
        f"SELECT {EDGE_COLUMNS} FROM read_parquet('{tiled_dir}/detail/edges/*/*/*.parquet')"
    )

    xmin, ymin, xmax, ymax = manifest["bbox"]

    def inside(p: tuple[float, float]) -> bool:
        return xmin <= p[0] <= xmax and ymin <= p[1] <= ymax

    results = []
    for name, start, goal in SAMPLE_ROUTES:
        if not (inside(start) and inside(goal)):
            continue
        tiles = {
            tuple(t[:3]): t for p in (start, goal) for t in tiles_around(manifest, p, radius_m)
        }
        paths = [str(tiled_dir / "detail" / "edges" / f"{z}/{x}/{y}.parquet") for z, x, y in tiles]
        detail = f" UNION ALL SELECT {EDGE_COLUMNS} FROM read_parquet({paths!r})" if paths else ""
        con.execute(f"CREATE OR REPLACE TABLE local AS SELECT * FROM major{detail}")
        a = _nearest_node(con, "local", start)
        b = _nearest_node(con, "local", goal)

        t = time.perf_counter()
        distance = _route_cost(con, "local", a, b)
        elapsed = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        shortest = _route_cost(con, "all_edges", a, b)
        full_elapsed = (time.perf_counter() - t) * 1000

        results.append(
            Evaluation(
                name=name,
                tiles=len(tiles),
                tile_bytes=sum(t[4] for t in tiles.values()),
                edges=con.execute("SELECT count(*) FROM local").fetchone()[0],
                distance=distance,
                shortest=shortest,
                elapsed_ms=elapsed,
                full_elapsed_ms=full_elapsed,
            )
        )
    return results


def print_table(results: list[Evaluation]) -> None:
    print("| 経路 | タイル | 読み込み量 | エッジ数 | 距離 | 最短距離 | 差 | 探索 | 全道路で探索 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in results:
        dist = f"{r.distance / 1000:.1f} km" if r.distance else "経路なし"
        short = f"{r.shortest / 1000:.1f} km" if r.shortest else "-"
        diff = f"{r.diff * 100:+.1f}%" if r.diff is not None else "-"
        print(
            f"| {r.name} | {r.tiles} 枚 | {r.tile_bytes / 1024:.0f} KB | {r.edges:,} | {dist} "
            f"| {short} | {diff} | {r.elapsed_ms:.0f} ms | {r.full_elapsed_ms:.0f} ms |"
        )
