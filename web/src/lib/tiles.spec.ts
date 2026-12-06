import { describe, expect, it } from 'vitest';
import { parseManifest, tileBounds, tilesAround, type TileEntry } from './tiles';

// 札幌駅（141.3508, 43.0687）は z15 で (29250, 12032) のタイルに入る
const SAPPORO: [number, number] = [141.3508, 43.0687];

describe('tileBounds', () => {
	it('タイルの範囲に、そのタイルに入る点が含まれる', () => {
		const [xmin, ymin, xmax, ymax] = tileBounds(15, 29250, 12032);
		expect(xmin).toBeLessThanOrEqual(SAPPORO[0]);
		expect(xmax).toBeGreaterThanOrEqual(SAPPORO[0]);
		expect(ymin).toBeLessThanOrEqual(SAPPORO[1]);
		expect(ymax).toBeGreaterThanOrEqual(SAPPORO[1]);
	});

	it('z0 は全世界', () => {
		const [xmin, ymin, xmax, ymax] = tileBounds(0, 0, 0);
		expect(xmin).toBe(-180);
		expect(xmax).toBe(180);
		expect(ymin).toBeCloseTo(-85.0511, 3);
		expect(ymax).toBeCloseTo(85.0511, 3);
	});
});

describe('tilesAround', () => {
	const tile = (z: number, x: number, y: number): TileEntry => [z, x, y, 0, 0, 0];
	const tiles = [
		tile(15, 29250, 12032), // 札幌駅を含む
		tile(15, 29251, 12032), // 東隣（約 1.2km 幅）
		tile(15, 29260, 12032), // 約 12km 東
		tile(11, 1828, 752) // 札幌駅を含む z11 のタイル
	];

	it('半径の範囲に重なるタイルだけを返す', () => {
		const found = tilesAround(tiles, SAPPORO, 1000).map(([z, x, y]) => `${z}/${x}/${y}`);
		expect(found).toEqual(['15/29250/12032', '15/29251/12032', '11/1828/752']);
	});

	it('半径を広げると遠くのタイルも入る', () => {
		expect(tilesAround(tiles, SAPPORO, 15000)).toHaveLength(4);
	});
});

describe('parseManifest', () => {
	it('対応していない version はエラーにする', () => {
		expect(() => parseManifest({ version: 1 })).toThrow();
		expect(() => parseManifest(null)).toThrow();
	});

	it('root にパスを辿る文字が入っていたらエラーにする', () => {
		const base = { version: 2, major: {}, detail: [] };
		expect(parseManifest({ ...base, root: '20261206T080000Z' }).root).toBe('20261206T080000Z');
		expect(() => parseManifest({ ...base, root: '../x' })).toThrow();
	});
});
