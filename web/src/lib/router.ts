import { DuckDBDataProtocol } from '@duckdb/duckdb-wasm';
import type { DuckDB } from './duckdb';
import { decodeCoords, joinPath, type LngLat, type PathEdge } from './geometry';

export interface RouteResult {
	/** 経路の線 */
	line: LngLat[];
	/** 経路の長さ（メートル） */
	distance: number;
	/** 通ったエッジの数 */
	edgeCount: number;
	/** 探索にかかった時間（ミリ秒） */
	elapsed: number;
}

export interface Node {
	id: number;
	lon: number;
	lat: number;
}

/** 経路探索の結果の 1 行 */
interface RouteRow {
	node: number;
	source: number;
	cost: number;
	coords: { toArray(): Int32Array };
}

const FILES = ['edges.parquet', 'edge_coords.parquet', 'nodes.parquet'] as const;

/** 1 つの範囲の道路データを読み込み、経路を探索する。 */
export class Router {
	constructor(private readonly duck: DuckDB) {}

	/** `baseUrl` にある Parquet を読み込み、メモリ上のテーブルにする。 */
	async load(baseUrl: string): Promise<{ edges: number; nodes: number }> {
		const { db, conn } = this.duck;
		for (const name of FILES) {
			const url = new URL(`${baseUrl}/${name}`, location.href).href;
			await db.registerFileURL(name, url, DuckDBDataProtocol.HTTP, false);
		}
		await conn.query(`
			CREATE OR REPLACE TABLE edges AS SELECT * FROM read_parquet('edges.parquet');
			CREATE OR REPLACE TABLE edge_coords AS SELECT * FROM read_parquet('edge_coords.parquet');
			CREATE OR REPLACE TABLE nodes AS SELECT * FROM read_parquet('nodes.parquet');
		`);
		const row = (
			await conn.query(
				'SELECT (SELECT count(*) FROM edges)::INTEGER AS edges, (SELECT count(*) FROM nodes)::INTEGER AS nodes'
			)
		).get(0)!;
		return { edges: row.edges as number, nodes: row.nodes as number };
	}

	/** 指定した地点に一番近いノードを返す。 */
	async nearestNode([lon, lat]: LngLat): Promise<Node | null> {
		// 経度 1 度の長さは緯度によって縮むので、cos(緯度) を掛けて距離を比べる
		const k = Math.cos((lat * Math.PI) / 180) ** 2;
		const result = await this.duck.conn.query(`
			SELECT id::INTEGER AS id, lon, lat FROM nodes
			ORDER BY (lon - ${num(lon)}) ^ 2 * ${num(k)} + (lat - ${num(lat)}) ^ 2
			LIMIT 1
		`);
		const row = result.get(0);
		return row ? { id: row.id as number, lon: row.lon as number, lat: row.lat as number } : null;
	}

	/** 2 つのノードの間の最短経路を求める。経路がなければ null を返す。 */
	async route(from: number, to: number): Promise<RouteResult | null> {
		const started = performance.now();
		const result = await this.duck.conn.query(`
			SELECT p.node::INTEGER AS node, e.source::INTEGER AS source, e.cost, c.coords
			FROM duckrouting_dijkstra(
				'SELECT id, source, target, cost, reverse_cost FROM edges',
				${int(from)}, ${int(to)}, directed := true
			) p
			JOIN edges e ON e.id = p.edge
			JOIN edge_coords c ON c.id = p.edge
			ORDER BY p.path_seq
		`);
		const elapsed = performance.now() - started;
		if (result.numRows === 0) return null;

		const edges: PathEdge[] = [];
		let distance = 0;
		for (const row of result.toArray() as RouteRow[]) {
			edges.push({
				node: row.node,
				source: row.source,
				points: decodeCoords(row.coords.toArray())
			});
			distance += row.cost;
		}
		return { line: joinPath(edges), distance, edgeCount: edges.length, elapsed };
	}
}

/** SQL に埋め込む数値を検証する（文字列が紛れ込まないようにする）。 */
function num(value: number): string {
	if (!Number.isFinite(value)) throw new Error(`数値ではない: ${value}`);
	return String(value);
}

function int(value: number): string {
	if (!Number.isSafeInteger(value)) throw new Error(`整数ではない: ${value}`);
	return String(value);
}
