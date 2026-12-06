import { describe, expect, it } from 'vitest';
import { cacheControl, contentType, objectKey } from './files.ts';

describe('objectKey', () => {
	it('/ とディレクトリは index.html にする', () => {
		expect(objectKey('/')).toBe('index.html');
		expect(objectKey('/docs/')).toBe('docs/index.html');
	});

	it('先頭の / を外し、エンコードを戻す', () => {
		expect(objectKey('/_app/immutable/a.js')).toBe('_app/immutable/a.js');
		expect(objectKey('/a%20b.txt')).toBe('a b.txt');
	});

	it('パスを辿る指定や不正なエンコードは拒否する', () => {
		expect(objectKey('/data/../secret')).toBeNull();
		expect(objectKey('/%2e%2e/secret')).toBeNull();
		expect(objectKey('/%E0%A4%A')).toBeNull();
	});
});

describe('contentType', () => {
	it('拡張子から決める', () => {
		expect(contentType('_app/immutable/assets/duckdb-eh.abc.wasm')).toBe('application/wasm');
		expect(contentType('data/hokkaido/tiled/manifest.json')).toBe(
			'application/json; charset=utf-8'
		);
		expect(contentType('x.parquet')).toBe('application/vnd.apache.parquet');
		expect(contentType('unknown.bin')).toBe('application/octet-stream');
	});
});

describe('cacheControl', () => {
	it('ハッシュ付きのファイルと日時ディレクトリの道路データは長くキャッシュする', () => {
		const immutable = 'public, max-age=31536000, immutable';
		expect(cacheControl('_app/immutable/chunks/a.js')).toBe(immutable);
		expect(cacheControl('data/hokkaido/tiled/20261206T082900Z/major/edges.parquet')).toBe(
			immutable
		);
	});

	it('index.html と manifest.json は毎回確かめさせる', () => {
		expect(cacheControl('index.html')).toBe('no-cache');
		expect(cacheControl('data/hokkaido/tiled/manifest.json')).toBe('no-cache');
	});

	it('それ以外は 1 時間', () => {
		expect(cacheControl('favicon.svg')).toBe('public, max-age=3600');
	});
});
