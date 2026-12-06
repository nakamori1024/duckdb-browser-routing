"""経路探索用のデータを、主要道路と細かい道路のタイルに分けて書き出す。

ブラウザは最初に主要道路だけを読み込み、出発地と目的地が決まったら、その周辺の
細かい道路のタイルだけを取りに行く（階層型の経路探索）。

出力（`out_dir` 以下）:

- manifest.json: 範囲・タイルの一覧などのメタデータ。`root` が下のファイルの置き場所
- {root}/ 書き出した日時（例: 20261206T080000Z）。以下はこの中
- major/edges.parquet: 主要道路の探索用データ
- major/coords/{z}/{x}/{y}.parquet: 主要道路の描画用の座標（ズーム `coords_zoom` の固定タイル）
- detail/edges/{z}/{x}/{y}.parquet: 細かい道路の探索用データ（四分木で分割したタイル）
- detail/coords/{z}/{x}/{y}.parquet: 細かい道路の描画用の座標（探索用と同じタイル）

タイルの番号は Web 地図と同じ XYZ 方式（Web メルカトル）。
"""

import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from dbr_pipeline.graph import COORD_SCALE
from dbr_pipeline.overture import BBox

# 主要道路とみなす Overture の class（高速道路・国道・主要地方道クラス）
MAJOR_CLASSES = ("motorway", "trunk", "primary", "secondary")

MANIFEST_VERSION = 2


@dataclass(frozen=True)
class TileOptions:
    """タイル分割の設定。"""

    # 細かい道路の四分木の最小・最大ズーム
    min_zoom: int = 11
    max_zoom: int = 15
    # 1 枚のタイルに入れるエッジ数の上限。超えたら 4 分割する（最大ズームを除く）
    max_edges: int = 4000
    # 主要道路の座標のタイルのズーム
    coords_zoom: int = 10
    major_classes: tuple[str, ...] = field(default=MAJOR_CLASSES)


def _create_macros(con: duckdb.DuckDBPyConnection) -> None:
    """経度・緯度から XYZ タイルの番号を求めるマクロ。"""
    con.execute(
        """
        CREATE OR REPLACE TEMP MACRO tile_x(lon, z) AS
            floor((lon + 180) / 360 * pow(2, z))::INTEGER;
        CREATE OR REPLACE TEMP MACRO tile_y(lat, z) AS
            floor((1 - ln(tan(radians(lat)) + 1 / cos(radians(lat))) / pi()) / 2 * pow(2, z))
            ::INTEGER;
        """
    )


def _prepare_edges(con: duckdb.DuckDBPyConnection, options: TileOptions) -> None:
    """edges に端点の座標と、主要道路かどうかを付けた tile_edges を作る。"""
    classes = ", ".join(f"'{c}'" for c in options.major_classes)
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE tile_edges AS
        SELECT
            e.id, e.source, e.target, e.cost, e.reverse_cost, e.class,
            a.lon::FLOAT AS x1, a.lat::FLOAT AS y1,
            b.lon::FLOAT AS x2, b.lat::FLOAT AS y2,
            (a.lon + b.lon) / 2 AS mx, (a.lat + b.lat) / 2 AS my,
            e.class IN ({classes}) AS is_major,
            e.geometry
        FROM edges e
        JOIN nodes a ON a.id = e.source
        JOIN nodes b ON b.id = e.target
        """
    )


def assign_detail_tiles(con: duckdb.DuckDBPyConnection, options: TileOptions) -> None:
    """細かい道路を四分木のタイルに割り当て、detail_tiles（id, z, x, y）を作る。

    エッジの中点が入るタイルに割り当てる。最小ズームから始めて、エッジ数が上限を超える
    タイルだけを 1 段ずつ細かくする。密な市街地は小さなタイル、郊外は大きなタイルになる。
    """
    con.execute(
        "CREATE OR REPLACE TEMP TABLE detail_tiles (id INTEGER, z INTEGER, x INTEGER, y INTEGER)"
    )
    con.execute(
        "CREATE OR REPLACE TEMP TABLE remaining AS "
        "SELECT id, mx, my FROM tile_edges WHERE NOT is_major"
    )
    for z in range(options.min_zoom, options.max_zoom + 1):
        con.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE candidates AS
            SELECT id, tile_x(mx, {z}) AS x, tile_y(my, {z}) AS y,
                   count(*) OVER (PARTITION BY tile_x(mx, {z}), tile_y(my, {z})) AS n
            FROM remaining
            """
        )
        limit = "TRUE" if z == options.max_zoom else f"n <= {options.max_edges}"
        con.execute(f"INSERT INTO detail_tiles SELECT id, {z}, x, y FROM candidates WHERE {limit}")
        con.execute(
            "CREATE OR REPLACE TEMP TABLE remaining AS SELECT r.* FROM remaining r "
            "ANTI JOIN detail_tiles d ON d.id = r.id"
        )


def _coords_sql(table: str) -> str:
    s = COORD_SCALE
    return f"""flatten(list_transform(
        range(1, ST_NPoints({table}.geometry) + 1),
        i -> [round(ST_X(ST_PointN({table}.geometry, i::INTEGER)) * {s})::INTEGER,
              round(ST_Y(ST_PointN({table}.geometry, i::INTEGER)) * {s})::INTEGER]
    ))"""


def _write_partitioned(
    con: duckdb.DuckDBPyConnection, sql: str, out_dir: Path, work_dir: Path
) -> dict[tuple[int, int, int], int]:
    """z, x, y 列ごとに Parquet を分けて `out_dir/{z}/{x}/{y}.parquet` に書き出す。

    DuckDB の PARTITION_BY は `z=.../x=.../y=.../data0.parquet` の形で書き出すので、
    書き出した後に XYZ のパスへ移す。並列に書き出すと 1 つのタイルが複数のファイルに
    分かれることがあるので、その場合は 1 つにまとめ直す。タイルごとのバイト数を返す。
    """
    if work_dir.exists():
        shutil.rmtree(work_dir)
    con.execute(
        f"""COPY ({sql}) TO '{work_dir}'
        (FORMAT parquet, COMPRESSION zstd, PARTITION_BY (z, x, y), FILENAME_PATTERN 'data')"""
    )
    sizes = {}
    for tile_dir in work_dir.glob("z=*/x=*/y=*"):
        z, x, y = (int(p.split("=")[1]) for p in tile_dir.parts[-3:])
        dest = out_dir / str(z) / str(x) / f"{y}.parquet"
        dest.parent.mkdir(parents=True, exist_ok=True)
        parts = sorted(tile_dir.glob("*.parquet"))
        if len(parts) == 1:
            parts[0].replace(dest)
        else:
            files = [str(p) for p in parts]
            con.execute(
                # パスの z=/x=/y= を列として読み込まないように、hive_partitioning を切る
                f"COPY (SELECT * FROM read_parquet({files!r}, hive_partitioning = false) "
                f"ORDER BY id) TO '{dest}' "
                "(FORMAT parquet, COMPRESSION zstd)"
            )
        sizes[(z, x, y)] = dest.stat().st_size
    shutil.rmtree(work_dir)
    return sizes


def _verify_counts(con: duckdb.DuckDBPyConnection, out_dir: Path) -> None:
    """書き出したファイルのエッジ数が、元のエッジ数と一致することを確かめる。"""
    expected = con.execute("SELECT count(*) FROM tile_edges").fetchone()[0]
    for kind in ("edges", "coords"):
        major = out_dir / "major" / ("edges.parquet" if kind == "edges" else "coords/*/*/*.parquet")
        detail = out_dir / "detail" / kind / "*/*/*.parquet"
        written = con.execute(
            f"SELECT count(DISTINCT id) FROM read_parquet(['{major}', '{detail}'])"
        ).fetchone()[0]
        if written != expected:
            raise RuntimeError(
                f"{kind} のエッジ数が合わない: 書き出し {written:,}、元 {expected:,}"
            )


@dataclass
class TileStats:
    major_edges: int
    major_bytes: int
    major_coords_tiles: int
    major_coords_bytes: int
    detail_edges: int
    detail_tiles: int
    detail_bytes: int
    detail_coords_bytes: int
    max_tile_bytes: int


def export_tiled(
    con: duckdb.DuckDBPyConnection,
    out_dir: Path,
    *,
    area: str,
    bbox: BBox,
    release: str,
    options: TileOptions = TileOptions(),
) -> TileStats:
    """edges と nodes のテーブルから、タイル分割したデータを書き出す。

    データは `out_dir/{書き出した日時}/` に書き、`out_dir/manifest.json` の `root` から指す。
    書き出すたびにパスが変わるので、配信時にデータのファイルを長くキャッシュさせても、
    古いタイルと新しいタイルが混ざらない。キャッシュさせないのは manifest.json だけでよい。
    """
    if out_dir.exists():
        shutil.rmtree(out_dir)
    created = datetime.now(UTC).replace(microsecond=0)
    root = created.strftime("%Y%m%dT%H%M%SZ")
    data_dir = out_dir / root
    data_dir.mkdir(parents=True)
    work_dir = out_dir / "_work"

    _create_macros(con)
    _prepare_edges(con, options)

    # 主要道路: 探索用は 1 ファイル、座標は固定ズームのタイル
    cz = options.coords_zoom
    major_path = data_dir / "major" / "edges.parquet"
    major_path.parent.mkdir(parents=True)
    con.execute(
        f"""COPY (
            SELECT id, source, target, cost, reverse_cost, class, x1, y1, x2, y2,
                   tile_x(mx, {cz})::SMALLINT AS cx, tile_y(my, {cz})::SMALLINT AS cy
            FROM tile_edges WHERE is_major ORDER BY cx, cy, id
        ) TO '{major_path}' (FORMAT parquet, COMPRESSION zstd)"""
    )
    major_coords = _write_partitioned(
        con,
        f"""SELECT {cz} AS z, tile_x(mx, {cz}) AS x, tile_y(my, {cz}) AS y, id,
                   {_coords_sql("tile_edges")} AS coords
            FROM tile_edges WHERE is_major ORDER BY id""",
        data_dir / "major" / "coords",
        work_dir,
    )

    # 細かい道路: 四分木のタイル
    assign_detail_tiles(con, options)
    detail_edges = _write_partitioned(
        con,
        """SELECT d.z, d.x, d.y, e.id, e.source, e.target, e.cost, e.reverse_cost, e.class,
                  e.x1, e.y1, e.x2, e.y2
           FROM tile_edges e JOIN detail_tiles d ON d.id = e.id ORDER BY e.id""",
        data_dir / "detail" / "edges",
        work_dir,
    )
    detail_coords = _write_partitioned(
        con,
        f"""SELECT d.z, d.x, d.y, e.id, {_coords_sql("e")} AS coords
           FROM tile_edges e JOIN detail_tiles d ON d.id = e.id ORDER BY e.id""",
        data_dir / "detail" / "coords",
        work_dir,
    )

    _verify_counts(con, data_dir)

    counts = {
        (z, x, y): n
        for z, x, y, n in con.execute(
            "SELECT z, x, y, count(*) FROM detail_tiles GROUP BY ALL"
        ).fetchall()
    }
    major_count = con.execute("SELECT count(*) FROM tile_edges WHERE is_major").fetchone()[0]

    manifest = {
        "version": MANIFEST_VERSION,
        "area": area,
        "bbox": [bbox.xmin, bbox.ymin, bbox.xmax, bbox.ymax],
        "release": release,
        "created": created.isoformat(),
        # タイルのパスはすべて root からの相対パス
        "root": root,
        "options": asdict(options),
        "major": {
            "edges": "major/edges.parquet",
            "edgeCount": major_count,
            "bytes": major_path.stat().st_size,
            "coordsZoom": cz,
        },
        # [z, x, y, エッジ数, 探索用のバイト数, 座標のバイト数]
        "detail": [
            [z, x, y, counts[(z, x, y)], size, detail_coords.get((z, x, y), 0)]
            for (z, x, y), size in sorted(detail_edges.items())
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, separators=(",", ":")))

    return TileStats(
        major_edges=major_count,
        major_bytes=major_path.stat().st_size,
        major_coords_tiles=len(major_coords),
        major_coords_bytes=sum(major_coords.values()),
        detail_edges=sum(counts.values()),
        detail_tiles=len(detail_edges),
        detail_bytes=sum(detail_edges.values()),
        detail_coords_bytes=sum(detail_coords.values()),
        max_tile_bytes=max(detail_edges.values(), default=0),
    )
