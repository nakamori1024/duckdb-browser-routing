"""DuckDB の接続と拡張の読み込み。"""

import duckdb


def connect(database: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """spatial・httpfs・duckrouting を読み込んだ接続を返す。"""
    con = duckdb.connect(database)
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("INSTALL duckrouting FROM community; LOAD duckrouting;")
    # Overture のバケットは us-west-2 にあり、認証なしで読める
    con.execute("SET s3_region = 'us-west-2';")
    return con
