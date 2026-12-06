import type { DuckDB } from './duckdb';
import { decodeCoords, joinPath, type LngLat, type PathEdge } from './geometry';
import { parseManifest, tileKey, tilesAround, type Manifest, type TileEntry } from './tiles';

/** ファイルの読み込みの記録 */
export interface LoadStats {
	files: number;
	bytes: number;
	elapsed: number;
}

export interface RouteResult {
	/** 経路の線 */
	line: LngLat[];
	/** 経路の長さ（メートル） */
	distance: number;
	/** 通ったエッジの数 */
	edgeCount: number;
	/** 探索に使ったエッジの数 */
	graphEdges: number;
	/** 探索にかかった時間（ミリ秒） */
	elapsed: number;
	/** 描画用の座標の読み込み */
	coords: LoadStats;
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

/**
 * タイル分割した道路データで、階層型の経路探索をする。
 *
 * - 最初に主要道路を全部読み込む
 * - 出発地・目的地の周りの細かい道路のタイルを、必要になったときに追加で読み込む
 * - 経路が決まってから、通るエッジの描画用の座標だけを読み込む
 *
 * 探索用のエッジは `graph` テーブル、描画用の座標は `coords` テーブルに溜めていく。
 * duckrouting はエッジのクエリを別の接続で実行するので、TEMP テーブルは使えない。
 */
export class Router {
	private readonly loadedTiles = new Set<string>();
	private readonly loadedCoords = new Set<string>();
	private fileSeq = 0;

	private constructor(
		private readonly duck: DuckDB,
		private readonly baseUrl: string,
		readonly manifest: Manifest
	) {}

	/** manifest.json と主要道路を読み込む。 */
	static async open(duck: DuckDB, baseUrl: string): Promise<{ router: Router; stats: LoadStats }> {
		const started = performance.now();
		const response = await fetch(resolve(baseUrl, 'manifest.json'));
		if (!response.ok) throw new Error(`manifest.json を取得できません: ${response.status}`);
		const text = await response.text();
		const router = new Router(duck, baseUrl, parseManifest(JSON.parse(text)));

		await duck.conn.query(`
			CREATE OR REPLACE TABLE graph (
				id INTEGER, source INTEGER, target INTEGER, cost FLOAT, reverse_cost FLOAT,
				x1 FLOAT, y1 FLOAT, x2 FLOAT, y2 FLOAT,
				major BOOLEAN, cz UTINYINT, cx INTEGER, cy INTEGER
			);
			CREATE OR REPLACE TABLE coords (id INTEGER, coords INTEGER[]);
		`);
		const { major } = router.manifest;
		const stats = await router.loadFiles([major.edges], ([file]) => [
			`INSERT INTO graph SELECT id, source, target, cost, reverse_cost, x1, y1, x2, y2,
				true, ${int(major.coordsZoom)}, cx, cy FROM read_parquet('${file}')`
		]);
		stats.files += 1;
		stats.bytes += text.length;
		stats.elapsed = performance.now() - started;
		return { router, stats };
	}

	/** 探索に使うエッジの数 */
	async graphEdges(): Promise<number> {
		const row = (await this.duck.conn.query('SELECT count(*)::INTEGER AS n FROM graph')).get(0)!;
		return row.n as number;
	}

	/** 読み込み済みの細かい道路のタイル */
	get tiles(): TileEntry[] {
		return this.manifest.detail.filter(([z, x, y]) => this.loadedTiles.has(tileKey(z, x, y)));
	}

	/** 点の周囲 `radiusM` メートルの細かい道路のタイルのうち、まだ読み込んでいないものを読み込む。 */
	async loadAround(points: LngLat[], radiusM: number): Promise<LoadStats> {
		const tiles = new Map<string, TileEntry>();
		for (const point of points) {
			for (const tile of tilesAround(this.manifest.detail, point, radiusM)) {
				const key = tileKey(tile[0], tile[1], tile[2]);
				if (!this.loadedTiles.has(key)) tiles.set(key, tile);
			}
		}
		const entries = [...tiles.values()];
		const stats = await this.loadFiles(
			entries.map(([z, x, y]) => `detail/edges/${tileKey(z, x, y)}.parquet`),
			(files) =>
				files.map(
					(file, i) =>
						`INSERT INTO graph SELECT id, source, target, cost, reverse_cost, x1, y1, x2, y2,
							false, ${int(entries[i][0])}, ${int(entries[i][1])}, ${int(entries[i][2])}
						FROM read_parquet('${file}')`
				)
		);
		for (const key of tiles.keys()) this.loadedTiles.add(key);
		return stats;
	}

	/** 読み込み済みのエッジの端点のうち、指定した地点に一番近いノードを返す。 */
	async nearestNode([lon, lat]: LngLat): Promise<Node | null> {
		// 経度 1 度の長さは緯度によって縮むので、cos(緯度)² を掛けて距離を比べる
		const k = Math.cos((lat * Math.PI) / 180) ** 2;
		const result = await this.duck.conn.query(`
			SELECT node::INTEGER AS id, x AS lon, y AS lat FROM (
				SELECT source AS node, x1 AS x, y1 AS y FROM graph
				UNION ALL SELECT target, x2, y2 FROM graph
			)
			ORDER BY (x - ${num(lon)}) ^ 2 * ${num(k)} + (y - ${num(lat)}) ^ 2
			LIMIT 1
		`);
		const row = result.get(0);
		return row ? { id: row.id as number, lon: row.lon as number, lat: row.lat as number } : null;
	}

	/** 2 つのノードの間の最短経路を求める。経路がなければ null を返す。 */
	async route(from: number, to: number): Promise<RouteResult | null> {
		const { conn } = this.duck;
		const graphEdges = await this.graphEdges();
		const started = performance.now();
		await conn.query(`
			CREATE OR REPLACE TABLE path AS
			SELECT p.path_seq, p.node, p.edge, g.source, g.cost, g.major, g.cz, g.cx, g.cy
			FROM duckrouting_dijkstra(
				'SELECT id, source, target, cost, reverse_cost FROM graph',
				${int(from)}, ${int(to)}, directed := true
			) p
			JOIN graph g ON g.id = p.edge
		`);
		const elapsed = performance.now() - started;

		// 経路が通るタイルの描画用の座標を読み込む
		const fileRows = await conn.query(`
			SELECT DISTINCT
				CASE WHEN major THEN 'major' ELSE 'detail' END
				|| '/coords/' || cz || '/' || cx || '/' || cy || '.parquet' AS file
			FROM path
		`);
		const needed = (fileRows.toArray() as { file: string }[])
			.map((row) => row.file)
			.filter((file) => !this.loadedCoords.has(file));
		const coords = await this.loadFiles(needed, (files) => [
			`INSERT INTO coords SELECT id, coords FROM read_parquet(${sqlList(files)})`
		]);
		for (const file of needed) this.loadedCoords.add(file);

		const result = await conn.query(`
			SELECT p.node::INTEGER AS node, p.source::INTEGER AS source, p.cost, c.coords
			FROM path p JOIN coords c ON c.id = p.edge
			ORDER BY p.path_seq
		`);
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
		return {
			line: joinPath(edges),
			distance,
			edgeCount: edges.length,
			graphEdges,
			elapsed,
			coords
		};
	}

	/**
	 * ファイルを並列に fetch して DuckDB に渡し、`sql` で取り込む。
	 *
	 * DuckDB の HTTP 読み込みに任せると、小さなファイルでも HEAD と Range のリクエストを
	 * 順番に送ることになるので、ここでは fetch でまとめて取得してからバッファとして登録する。
	 */
	private async loadFiles(paths: string[], sql: (files: string[]) => string[]): Promise<LoadStats> {
		const started = performance.now();
		if (paths.length === 0) return { files: 0, bytes: 0, elapsed: 0 };
		const { db, conn } = this.duck;
		const buffers = await Promise.all(
			paths.map(async (path) => {
				const response = await fetch(resolve(this.baseUrl, `${this.manifest.root}/${path}`));
				if (!response.ok) throw new Error(`${path} を取得できません: ${response.status}`);
				return new Uint8Array(await response.arrayBuffer());
			})
		);
		const bytes = buffers.reduce((sum, b) => sum + b.byteLength, 0);
		const names = paths.map(() => `f${this.fileSeq++}.parquet`);
		await Promise.all(names.map((name, i) => db.registerFileBuffer(name, buffers[i])));
		try {
			await conn.query(sql(names).join(';\n'));
		} finally {
			await Promise.all(names.map((name) => db.dropFile(name)));
		}
		return { files: paths.length, bytes, elapsed: performance.now() - started };
	}
}

function resolve(baseUrl: string, path: string): string {
	return new URL(`${baseUrl}/${path}`, location.href).href;
}

/** ファイル名の一覧を SQL のリストにする（ファイル名は自分で付けた f<連番>.parquet だけ）。 */
function sqlList(names: string[]): string {
	return `[${names.map((name) => `'${name}'`).join(', ')}]`;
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
