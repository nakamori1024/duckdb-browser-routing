import type { LngLat } from './geometry';

/** 細かい道路のタイル 1 枚の情報: z, x, y, エッジ数, 探索用のバイト数, 座標のバイト数 */
export type TileEntry = [
	z: number,
	x: number,
	y: number,
	count: number,
	bytes: number,
	coordsBytes: number
];

/** パイプラインが書き出す manifest.json */
export interface Manifest {
	version: 2;
	area: string;
	bbox: [xmin: number, ymin: number, xmax: number, ymax: number];
	release: string;
	created: string;
	/** タイルのファイルの置き場所（manifest.json からの相対パス）。書き出すたびに変わる */
	root: string;
	major: { edges: string; edgeCount: number; bytes: number; coordsZoom: number };
	detail: TileEntry[];
}

export function parseManifest(value: unknown): Manifest {
	const manifest = value as Partial<Manifest> | null;
	if (manifest?.version !== 2) {
		throw new Error(`manifest.json の version に対応していません: ${String(manifest?.version)}`);
	}
	if (!manifest.major || !Array.isArray(manifest.detail)) {
		throw new Error('manifest.json に major または detail がありません');
	}
	if (typeof manifest.root !== 'string' || !/^[0-9A-Za-z]+$/.test(manifest.root)) {
		throw new Error(`manifest.json の root が不正です: ${String(manifest.root)}`);
	}
	return manifest as Manifest;
}

/** XYZ タイルの範囲（xmin, ymin, xmax, ymax）を経度・緯度で返す。 */
export function tileBounds(z: number, x: number, y: number): [number, number, number, number] {
	const n = 2 ** z;
	const lat = (yy: number) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * yy) / n))) * 180) / Math.PI;
	return [(x / n) * 360 - 180, lat(y + 1), ((x + 1) / n) * 360 - 180, lat(y)];
}

/** 点の周囲 `radiusM` メートルの正方形に重なるタイルを返す。 */
export function tilesAround(tiles: TileEntry[], [lon, lat]: LngLat, radiusM: number): TileEntry[] {
	const dy = radiusM / 111_320;
	const dx = dy / Math.cos((lat * Math.PI) / 180);
	return tiles.filter(([z, x, y]) => {
		const [xmin, ymin, xmax, ymax] = tileBounds(z, x, y);
		return xmin <= lon + dx && xmax >= lon - dx && ymin <= lat + dy && ymax >= lat - dy;
	});
}

export const tileKey = (z: number, x: number, y: number) => `${z}/${x}/${y}`;
