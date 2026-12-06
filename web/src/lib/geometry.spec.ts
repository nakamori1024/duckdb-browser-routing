import { describe, expect, it } from 'vitest';
import { decodeCoords, joinPath } from './geometry';

describe('decodeCoords', () => {
	it('整数の配列を経度・緯度の組に戻す', () => {
		expect(decodeCoords([141_350_000, 43_060_000, 141_360_000, 43_070_000])).toEqual([
			[141.35, 43.06],
			[141.36, 43.07]
		]);
	});

	it('Int32Array も受け付ける', () => {
		expect(decodeCoords(new Int32Array([1_000_000, 2_000_000]))).toEqual([[1, 2]]);
	});
});

describe('joinPath', () => {
	it('エッジの向きに合わせてつなぎ、重複する点を除く', () => {
		const line = joinPath([
			// ノード 1 → 2 を順方向に通る
			{
				node: 1,
				source: 1,
				points: [
					[0, 0],
					[1, 0]
				]
			},
			// ノード 2 → 3 を、source = 3 のエッジの逆方向に通る
			{
				node: 2,
				source: 3,
				points: [
					[1, 1],
					[1, 0]
				]
			}
		]);
		expect(line).toEqual([
			[0, 0],
			[1, 0],
			[1, 1]
		]);
	});

	it('エッジがなければ空の線を返す', () => {
		expect(joinPath([])).toEqual([]);
	});
});
