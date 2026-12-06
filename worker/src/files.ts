/** URL のパスを R2 のキーに変える。辿れないパスなら null を返す。 */
export function objectKey(pathname: string): string | null {
	let path: string;
	try {
		path = decodeURIComponent(pathname);
	} catch {
		return null;
	}
	const segments = path.split('/').slice(1);
	if (segments.some((s) => s === '.' || s === '..' || s.includes('\\'))) return null;
	const key = segments.join('/');
	if (key === '' || key.endsWith('/')) return `${key}index.html`;
	return key;
}

const CONTENT_TYPES: Record<string, string> = {
	html: 'text/html; charset=utf-8',
	js: 'text/javascript; charset=utf-8',
	css: 'text/css; charset=utf-8',
	json: 'application/json; charset=utf-8',
	wasm: 'application/wasm',
	parquet: 'application/vnd.apache.parquet',
	svg: 'image/svg+xml',
	png: 'image/png',
	ico: 'image/x-icon',
	txt: 'text/plain; charset=utf-8',
	webmanifest: 'application/manifest+json'
};

/** キーの拡張子から Content-Type を決める。 */
export function contentType(key: string): string {
	const ext = key.slice(key.lastIndexOf('.') + 1).toLowerCase();
	return CONTENT_TYPES[ext] ?? 'application/octet-stream';
}

const IMMUTABLE = 'public, max-age=31536000, immutable';

/**
 * キーから Cache-Control を決める。
 *
 * - SvelteKit が出力するファイル名にハッシュが入ったファイル（_app/immutable/）と、
 *   書き出した日時のディレクトリに入った道路データは、中身が変わらないので長くキャッシュする
 * - index.html と manifest.json は、新しいファイルを指せるように毎回確かめさせる
 */
export function cacheControl(key: string): string {
	if (key.startsWith('_app/immutable/')) return IMMUTABLE;
	if (/^data\/[^/]+\/tiled\/[0-9A-Za-z]+\//.test(key)) return IMMUTABLE;
	if (key.endsWith('.html') || key.endsWith('manifest.json')) return 'no-cache';
	return 'public, max-age=3600';
}
