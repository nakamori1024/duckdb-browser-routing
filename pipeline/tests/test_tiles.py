import json

import duckdb
import pytest

from dbr_pipeline import graph, tiles
from dbr_pipeline.overture import BBox


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("INSTALL spatial; LOAD spatial;")
    c.execute("INSTALL duckrouting FROM community; LOAD duckrouting;")
    return c


def grid_segments_sql(
    n: int, step: float, origin=(141.35, 43.06), cls="residential", prefix="g"
) -> str:
    """n × n の格子状の道路網（横線と縦線）を segment として作る。"""
    x0, y0 = origin
    rows = []

    def node(i, j):
        return f"{prefix}n{i}_{j}"

    for i in range(n):
        for j in range(n - 1):
            # 横線 (i, j) - (i, j+1) と縦線 (j, i) - (j+1, i)
            for seg_id, a, b, (ax, ay), (bx, by) in [
                (f"{prefix}h{i}_{j}", node(i, j), node(i, j + 1), (j, i), (j + 1, i)),
                (f"{prefix}v{i}_{j}", node(j, i), node(j + 1, i), (i, j), (i, j + 1)),
            ]:
                wkt = (
                    f"LINESTRING({x0 + ax * step} {y0 + ay * step}, "
                    f"{x0 + bx * step} {y0 + by * step})"
                )
                rows.append(
                    f"('{seg_id}', '{cls}', [{{'connector_id': '{a}', 'at': 0.0}}, "
                    f"{{'connector_id': '{b}', 'at': 1.0}}], ST_GeomFromText('{wkt}'))"
                )
    return f"SELECT * FROM (VALUES {', '.join(rows)}) t(id, class, connectors, geometry)"


def test_tile_xy_macros_match_known_tile(con):
    tiles._create_macros(con)
    # 札幌駅（141.3508, 43.0687）はズーム 15 で x=29250, y=12032
    assert con.execute("SELECT tile_x(141.3508, 15), tile_y(43.0687, 15)").fetchone() == (
        29250,
        12032,
    )


def test_dense_area_is_split_into_smaller_tiles(con):
    # 約 3.3km 四方に 40 × 40 の格子（エッジ約 3,000 本）
    graph.build_graph(con, grid_segments_sql(40, 0.001))
    options = tiles.TileOptions(min_zoom=11, max_zoom=15, max_edges=500)
    tiles._create_macros(con)
    tiles._prepare_edges(con, options)
    tiles.assign_detail_tiles(con, options)

    # すべての細かい道路が、ちょうど 1 枚のタイルに割り当てられる
    n_edges, n_assigned, n_unique = con.execute(
        """SELECT (SELECT count(*) FROM tile_edges WHERE NOT is_major),
                  (SELECT count(*) FROM detail_tiles),
                  (SELECT count(DISTINCT id) FROM detail_tiles)"""
    ).fetchone()
    assert n_edges == n_assigned == n_unique

    # 上限を超えるタイルは最大ズームのものだけ
    over = con.execute(
        "SELECT count(*) FROM (SELECT z FROM detail_tiles GROUP BY z, x, y "
        "HAVING count(*) > 500 AND z < 15)"
    ).fetchone()[0]
    assert over == 0
    assert con.execute("SELECT min(z) FROM detail_tiles").fetchone()[0] > 11


def test_tiles_do_not_overlap(con):
    graph.build_graph(con, grid_segments_sql(40, 0.001))
    options = tiles.TileOptions(min_zoom=11, max_zoom=15, max_edges=300)
    tiles._create_macros(con)
    tiles._prepare_edges(con, options)
    tiles.assign_detail_tiles(con, options)

    found = con.execute("SELECT DISTINCT z, x, y FROM detail_tiles").fetchall()
    # どのタイルも、別のタイルの子孫になっていない（四分木の葉だけが残っている）
    keys = set(found)
    for z, x, y in found:
        for pz in range(options.min_zoom, z):
            d = z - pz
            assert (pz, x >> d, y >> d) not in keys


def test_export_tiled_writes_major_and_detail(con, tmp_path):
    major = grid_segments_sql(3, 0.01, origin=(141.30, 43.00), cls="primary", prefix="major")
    minor = grid_segments_sql(20, 0.001, origin=(141.30, 43.00))
    graph.build_graph(con, f"{major} UNION ALL {minor}")
    options = tiles.TileOptions(min_zoom=12, max_zoom=15, max_edges=200)
    stats = tiles.export_tiled(
        con,
        tmp_path / "out",
        area="test",
        bbox=BBox(141.3, 43.0, 141.33, 43.03),
        release="2026-11-18.0",
        options=options,
    )

    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text())
    out = tmp_path / "out" / manifest["root"]
    assert manifest["major"]["edgeCount"] == stats.major_edges == 12
    assert len(manifest["detail"]) == stats.detail_tiles > 1

    # タイルのファイルを全部読むと、元の細かい道路が過不足なく揃う
    detail_ids = con.execute(
        f"SELECT count(*), count(DISTINCT id) FROM read_parquet('{out}/detail/edges/*/*/*.parquet')"
    ).fetchone()
    assert detail_ids == (stats.detail_edges, stats.detail_edges)
    assert (
        stats.major_edges + stats.detail_edges
        == con.execute("SELECT count(*) FROM edges").fetchone()[0]
    )

    # 主要道路の座標タイルは、edges.parquet の cx, cy で引ける
    cx, cy = con.execute(
        f"SELECT cx, cy FROM read_parquet('{out}/major/edges.parquet') LIMIT 1"
    ).fetchone()
    assert (out / "major" / "coords" / "10" / str(cx) / f"{cy}.parquet").exists()

    # 探索用のデータには端点の座標が入っている
    cols = [
        r[0]
        for r in con.execute(
            # union_by_name で、どれか 1 つのファイルにでも余分な列があれば検出する
            f"DESCRIBE SELECT * FROM read_parquet('{out}/detail/edges/*/*/*.parquet', "
            "union_by_name = true, hive_partitioning = false)"
        ).fetchall()
    ]
    assert cols == [
        "id",
        "source",
        "target",
        "cost",
        "reverse_cost",
        "class",
        "x1",
        "y1",
        "x2",
        "y2",
    ]
