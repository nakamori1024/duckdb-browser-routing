import duckdb
import pytest

from dbr_pipeline import graph
from dbr_pipeline.overture import BBox


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("INSTALL spatial; LOAD spatial;")
    c.execute("INSTALL duckrouting FROM community; LOAD duckrouting;")
    return c


def segments_sql(rows: list[tuple[str, str, list[tuple[str, float]], str]]) -> str:
    """テスト用の segment を SQL の VALUES で作る。"""
    values = []
    for seg_id, cls, connectors, wkt in rows:
        conns = ", ".join(f"{{'connector_id': '{c}', 'at': {a}}}" for c, a in connectors)
        values.append(f"('{seg_id}', '{cls}', [{conns}], ST_GeomFromText('{wkt}'))")
    return "SELECT * FROM (VALUES " + ", ".join(values) + ") t(id, class, connectors, geometry)"


def test_segment_is_split_at_connectors(con):
    # 途中に交差点 b を持つ 1 本の segment は、a-b と b-c の 2 本のエッジになる
    sql = segments_sql(
        [("s1", "residential", [("a", 0.0), ("b", 0.5), ("c", 1.0)], "LINESTRING(0 0, 0.02 0)")]
    )
    graph.build_graph(con, sql)

    edges = con.execute("SELECT source, target, cost FROM edges ORDER BY id").fetchall()
    assert len(edges) == 2
    assert edges[0][1] == edges[1][0]  # 1 本目の終点 = 2 本目の始点（交差点 b）
    # 赤道上の経度 0.01 度は約 1113m
    assert edges[0][2] == pytest.approx(1113.2, rel=1e-3)
    assert con.execute("SELECT count(*) FROM nodes").fetchone()[0] == 3


def test_segments_sharing_connector_are_connected(con):
    sql = segments_sql(
        [
            ("s1", "residential", [("a", 0.0), ("b", 1.0)], "LINESTRING(0 0, 0.01 0)"),
            ("s2", "residential", [("b", 0.0), ("c", 1.0)], "LINESTRING(0.01 0, 0.01 0.01)"),
        ]
    )
    graph.build_graph(con, sql)
    a, c = con.execute("SELECT min(id), max(id) FROM nodes").fetchone()
    route = con.execute(
        "SELECT count(*) FROM duckrouting_dijkstra("
        "'SELECT id, source, target, cost, reverse_cost FROM edges', ?, ?, directed := false)",
        [a, c],
    ).fetchone()[0]
    assert route == 3  # a → b → c


def test_keep_largest_component_removes_isolated_roads(con):
    sql = segments_sql(
        [
            ("s1", "residential", [("a", 0.0), ("b", 1.0)], "LINESTRING(0 0, 0.01 0)"),
            ("s2", "residential", [("b", 0.0), ("c", 1.0)], "LINESTRING(0.01 0, 0.02 0)"),
            ("s3", "service", [("x", 0.0), ("y", 1.0)], "LINESTRING(1 1, 1.01 1)"),
        ]
    )
    graph.build_graph(con, sql)
    removed, n_components = graph.keep_largest_component(con)

    assert (removed, n_components) == (1, 2)
    assert con.execute("SELECT count(*) FROM edges").fetchone()[0] == 2
    assert con.execute("SELECT count(*) FROM nodes").fetchone()[0] == 3


def test_export_writes_coords_as_scaled_integers(con, tmp_path):
    sql = segments_sql(
        [("s1", "residential", [("a", 0.0), ("b", 1.0)], "LINESTRING(141.35 43.06, 141.36 43.07)")]
    )
    graph.build_graph(con, sql)
    graph.export(con, tmp_path)

    coords = con.execute(
        f"SELECT coords FROM read_parquet('{tmp_path / 'edge_coords.parquet'}')"
    ).fetchone()[0]
    assert coords == [141_350_000, 43_060_000, 141_360_000, 43_070_000]


def test_bbox_parse():
    assert BBox.parse("141.3,43.0,141.4,43.1") == BBox(141.3, 43.0, 141.4, 43.1)
    with pytest.raises(ValueError):
        BBox.parse("141.3,43.0,141.4")
    with pytest.raises(ValueError):
        BBox.parse("141.4,43.0,141.3,43.1")
