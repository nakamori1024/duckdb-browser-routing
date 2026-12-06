/** パイプラインで座標を整数にしたときの倍率（経度・緯度 × 10^6） */
export const COORD_SCALE = 1_000_000;

export type LngLat = [number, number];

/** [経度, 緯度, 経度, 緯度, ...] を 10^6 倍した整数の配列を、座標の配列に戻す。 */
export function decodeCoords(coords: ArrayLike<number>): LngLat[] {
	const points: LngLat[] = [];
	for (let i = 0; i + 1 < coords.length; i += 2) {
		points.push([coords[i] / COORD_SCALE, coords[i + 1] / COORD_SCALE]);
	}
	return points;
}

export interface PathEdge {
	/** このエッジを通り始めるノード */
	node: number;
	/** エッジの始点（source）のノード */
	source: number;
	/** エッジの座標（source → target の向き） */
	points: LngLat[];
}

/**
 * 経路のエッジを順につなぎ、1 本の線にする。
 *
 * 向きを考慮しない探索では、エッジを target → source の向きに通ることがある。
 * その場合は座標を逆順にしてからつなぐ。
 */
export function joinPath(edges: PathEdge[]): LngLat[] {
	const line: LngLat[] = [];
	for (const edge of edges) {
		const points = edge.node === edge.source ? edge.points : [...edge.points].reverse();
		// 前のエッジの終点と次のエッジの始点は同じ点なので、重複を除く
		line.push(...(line.length > 0 ? points.slice(1) : points));
	}
	return line;
}
