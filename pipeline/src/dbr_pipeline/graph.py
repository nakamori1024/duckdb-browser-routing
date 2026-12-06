"""Overture の segment を、経路探索用のノードとエッジに組み直す。

Overture の segment は途中に複数の交差点（connector）を含む長い線なので、
connector の位置で線を分割し、「交差点間の道路」をエッジにする。
"""

from pathlib import Path

import duckdb

# 座標を整数で持つときの倍率（経度・緯度 × 10^6 で約 0.1m の精度）
COORD_SCALE = 1_000_000


def build_graph(con: duckdb.DuckDBPyConnection, segments_sql: str) -> None:
    """`segments_sql`（id, class, connectors, geometry）から edges と nodes のテーブルを作る。

    - edges: id, source, target, cost, reverse_cost, class, geometry
    - nodes: id, lon, lat

    cost は楕円体上の長さ（メートル）。一方通行は今のところ考慮せず、reverse_cost = cost とする。
    """
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE segment_connectors AS
        SELECT
            s.id AS segment_id,
            s.class,
            s.geometry,
            c.connector_id,
            c."at"
        FROM ({segments_sql}) s, unnest(s.connectors) AS u(c)
        """
    )
    # connector の文字列 ID を整数のノード ID に置き換える
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE connector_ids AS
        SELECT connector_id, row_number() OVER (ORDER BY connector_id) AS node_id
        FROM (SELECT DISTINCT connector_id FROM segment_connectors)
        """
    )
    # 同じ segment の中で、隣り合う connector の間を 1 本のエッジにする
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE edge_parts AS
        WITH ordered AS (
            SELECT
                segment_id,
                class,
                geometry,
                connector_id,
                "at",
                lead(connector_id) OVER w AS next_connector_id,
                lead("at") OVER w AS next_at
            FROM segment_connectors
            WINDOW w AS (PARTITION BY segment_id ORDER BY "at")
        )
        SELECT
            o.segment_id,
            o.class,
            a.node_id AS source,
            b.node_id AS target,
            ST_LineSubstring(o.geometry, o."at", o.next_at) AS geometry
        FROM ordered o
        JOIN connector_ids a ON a.connector_id = o.connector_id
        JOIN connector_ids b ON b.connector_id = o.next_connector_id
        WHERE o.next_connector_id IS NOT NULL
          AND o.next_at > o."at"
          AND o.connector_id <> o.next_connector_id
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TABLE edges AS
        SELECT
            row_number() OVER (ORDER BY segment_id, source, target)::INTEGER AS id,
            source::INTEGER AS source,
            target::INTEGER AS target,
            ST_Length_Spheroid(ST_FlipCoordinates(geometry))::FLOAT AS cost,
            ST_Length_Spheroid(ST_FlipCoordinates(geometry))::FLOAT AS reverse_cost,
            class,
            geometry
        FROM edge_parts
        WHERE NOT ST_IsEmpty(geometry)
        """
    )
    # ノードの位置は、そのノードを始点・終点とするエッジの端点から取る
    con.execute(
        """
        CREATE OR REPLACE TABLE nodes AS
        SELECT id, any_value(lon) AS lon, any_value(lat) AS lat
        FROM (
            SELECT source AS id, ST_X(ST_StartPoint(geometry)) AS lon,
                   ST_Y(ST_StartPoint(geometry)) AS lat FROM edges
            UNION ALL
            SELECT target AS id, ST_X(ST_EndPoint(geometry)) AS lon,
                   ST_Y(ST_EndPoint(geometry)) AS lat FROM edges
        )
        GROUP BY id
        """
    )


def keep_largest_component(con: duckdb.DuckDBPyConnection) -> tuple[int, int]:
    """最大の連結成分だけを残す。削除したエッジ数と、成分の数を返す。

    道路網には、本体とつながっていない小さなまとまりが多数ある。
    そこを出発地や目的地に選ぶと「経路なし」になるので、前処理で取り除く。
    """
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE components AS
        SELECT component, node
        FROM duckrouting_connected_components(
            'SELECT id, source, target, cost, reverse_cost FROM edges'
        )
        """
    )
    n_components = con.execute("SELECT count(DISTINCT component) FROM components").fetchone()[0]
    before = con.execute("SELECT count(*) FROM edges").fetchone()[0]
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE largest_nodes AS
        SELECT node FROM components
        WHERE component = (
            SELECT component FROM components GROUP BY component ORDER BY count(*) DESC LIMIT 1
        )
        """
    )
    con.execute("DELETE FROM edges WHERE source NOT IN (SELECT node FROM largest_nodes)")
    con.execute("DELETE FROM nodes WHERE id NOT IN (SELECT node FROM largest_nodes)")
    after = con.execute("SELECT count(*) FROM edges").fetchone()[0]
    return before - after, n_components


def export(con: duckdb.DuckDBPyConnection, out_dir: Path) -> dict[str, int]:
    """ブラウザで読む Parquet を書き出し、各ファイルのバイト数を返す。

    - edges.parquet: 探索用（id, source, target, cost, reverse_cost, class）
    - edge_coords.parquet: 描画用（id, coords）。coords は [経度, 緯度, 経度, 緯度, ...] を
      10^6 倍した整数の配列
    - nodes.parquet: 出発地・目的地に一番近いノードを探すための位置

    探索に必要な列と、描画にしか使わない座標を分けておくと、探索のための転送量を減らせる。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    s = COORD_SCALE
    files = {
        "edges.parquet": """
            SELECT id, source, target, cost, reverse_cost, class FROM edges ORDER BY id
        """,
        "edge_coords.parquet": f"""
            SELECT id, flatten(list_transform(
                range(1, ST_NPoints(geometry) + 1),
                i -> [round(ST_X(ST_PointN(geometry, i::INTEGER)) * {s})::INTEGER,
                      round(ST_Y(ST_PointN(geometry, i::INTEGER)) * {s})::INTEGER]
            )) AS coords
            FROM edges ORDER BY id
        """,
        "nodes.parquet": "SELECT id, lon, lat FROM nodes ORDER BY id",
    }
    sizes = {}
    for name, sql in files.items():
        path = out_dir / name
        con.execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
        sizes[name] = path.stat().st_size
    return sizes
