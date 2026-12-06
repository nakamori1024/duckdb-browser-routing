"""Overture Maps から道路の segment を取り出す。"""

from dataclasses import dataclass
from pathlib import Path

import duckdb

DEFAULT_RELEASE = "2026-11-18.0"

# 車で通れる道路の種別（Overture の class）。歩道・自転車道・階段・林道（track）などは除く
CAR_CLASSES = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "service",
)


@dataclass(frozen=True)
class BBox:
    """経度・緯度のバウンディングボックス。"""

    xmin: float
    ymin: float
    xmax: float
    ymax: float

    @classmethod
    def parse(cls, text: str) -> BBox:
        """`xmin,ymin,xmax,ymax` の形式の文字列から作る。"""
        values = [float(v) for v in text.split(",")]
        if len(values) != 4:
            raise ValueError(f"bbox は xmin,ymin,xmax,ymax の 4 つの数値で指定する: {text}")
        bbox = cls(*values)
        if bbox.xmin >= bbox.xmax or bbox.ymin >= bbox.ymax:
            raise ValueError(f"bbox の最小値が最大値以上になっている: {text}")
        return bbox


def segment_path(release: str) -> str:
    return (
        f"s3://overturemaps-us-west-2/release/{release}/theme=transportation/type=segment/*.parquet"
    )


def extract_segments(
    con: duckdb.DuckDBPyConnection,
    bbox: BBox,
    out_path: Path,
    release: str = DEFAULT_RELEASE,
) -> int:
    """bbox に入る車道の segment を Parquet に保存し、件数を返す。

    S3 から読み込むのは時間がかかるので、保存したファイルを以降の処理で使い回す。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    classes = ", ".join(f"'{c}'" for c in CAR_CLASSES)
    con.execute(
        f"""
        COPY (
            SELECT id, class, connectors, geometry
            FROM read_parquet('{segment_path(release)}')
            WHERE subtype = 'road'
              AND class IN ({classes})
              AND bbox.xmin <= {bbox.xmax} AND bbox.xmax >= {bbox.xmin}
              AND bbox.ymin <= {bbox.ymax} AND bbox.ymax >= {bbox.ymin}
        ) TO '{out_path}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    return con.execute(f"SELECT count(*) FROM read_parquet('{out_path}')").fetchone()[0]
