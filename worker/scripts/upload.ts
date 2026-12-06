/**
 * ビルドしたサイトと道路データを R2 にアップロードする。
 *
 *   node scripts/upload.ts [--area hokkaido] [--local] [--prune] [--dry-run]
 *
 * - web/build/ のサイト（data/ を除く）と、web/static/data/<area>/tiled/ の道路データを送る
 * - 中身が同じファイル（MD5 が ETag と一致するもの）は送らない
 * - --local: wrangler dev が使うローカルの R2 に送る（認証情報は不要）
 * - --prune: 今回送るファイルの一覧にない、古いオブジェクトを削除する
 *
 * R2 に送るときは、R2 の API トークンを次の環境変数（または worker/.env）で渡す:
 *   R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET（省略時 duckdb-browser-routing）
 */
import { createHash } from 'node:crypto';
import { readdir, readFile } from 'node:fs/promises';
import { join, relative, sep } from 'node:path';
import { parseArgs } from 'node:util';
import { contentType } from '../src/files.ts';

const ROOT = join(import.meta.dirname, '..', '..');
const BUILD_DIR = join(ROOT, 'web', 'build');
const DATA_DIR = join(ROOT, 'web', 'static', 'data');
const DEFAULT_BUCKET = 'duckdb-browser-routing';
const CONCURRENCY = 16;

interface Store {
	/** キーと ETag（MD5 の 16 進） */
	list(): Promise<Map<string, string>>;
	put(key: string, body: Uint8Array, type: string): Promise<void>;
	delete(keys: string[]): Promise<void>;
	close(): Promise<void>;
}

interface LocalFile {
	key: string;
	path: string;
}

async function walk(dir: string): Promise<string[]> {
	const entries = await readdir(dir, { recursive: true, withFileTypes: true });
	return entries.filter((e) => e.isFile()).map((e) => join(e.parentPath, e.name));
}

const toKey = (base: string, path: string) => relative(base, path).split(sep).join('/');

/** アップロードするファイルを集める。 */
async function collect(area: string): Promise<LocalFile[]> {
	const site = (await walk(BUILD_DIR))
		.map((path) => ({ key: toKey(BUILD_DIR, path), path }))
		.filter(({ key }) => !key.startsWith('data/') && key !== '.DS_Store');
	if (!site.some(({ key }) => key === 'index.html')) {
		throw new Error(`${BUILD_DIR} に index.html がありません。先に web で pnpm build してください`);
	}

	const tiled = join(DATA_DIR, area, 'tiled');
	const manifest = JSON.parse(await readFile(join(tiled, 'manifest.json'), 'utf8')) as {
		root: string;
	};
	const data = [join(tiled, 'manifest.json'), ...(await walk(join(tiled, manifest.root)))].map(
		(path) => ({ key: `data/${area}/tiled/${toKey(tiled, path)}`, path })
	);
	return [...site, ...data];
}

/** wrangler dev が使うローカルの R2 */
async function localStore(): Promise<Store> {
	const { getPlatformProxy } = await import('wrangler');
	const proxy = await getPlatformProxy<Env>();
	const bucket = proxy.env.BUCKET;
	return {
		async list() {
			const found = new Map<string, string>();
			let cursor: string | undefined;
			do {
				const page = await bucket.list({ cursor, limit: 1000 });
				for (const object of page.objects) found.set(object.key, object.etag);
				cursor = page.truncated ? page.cursor : undefined;
			} while (cursor);
			return found;
		},
		async put(key, body, type) {
			await bucket.put(key, body, { httpMetadata: { contentType: type } });
		},
		async delete(keys) {
			if (keys.length > 0) await bucket.delete(keys);
		},
		close: () => proxy.dispose()
	};
}

/** R2 の S3 互換 API */
async function remoteStore(): Promise<Store> {
	const s3 = await import('@aws-sdk/client-s3');
	const env = (name: string) => {
		const value = process.env[name];
		if (!value) throw new Error(`環境変数 ${name} を設定してください`);
		return value;
	};
	const bucket = process.env.R2_BUCKET || DEFAULT_BUCKET;
	const client = new s3.S3Client({
		region: 'auto',
		endpoint: `https://${env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com`,
		credentials: {
			accessKeyId: env('R2_ACCESS_KEY_ID'),
			secretAccessKey: env('R2_SECRET_ACCESS_KEY')
		}
	});
	return {
		async list() {
			const found = new Map<string, string>();
			let token: string | undefined;
			do {
				const page = await client.send(
					new s3.ListObjectsV2Command({ Bucket: bucket, ContinuationToken: token })
				);
				for (const object of page.Contents ?? []) {
					if (object.Key && object.ETag) found.set(object.Key, object.ETag.replaceAll('"', ''));
				}
				token = page.IsTruncated ? page.NextContinuationToken : undefined;
			} while (token);
			return found;
		},
		async put(key, body, type) {
			await client.send(
				new s3.PutObjectCommand({ Bucket: bucket, Key: key, Body: body, ContentType: type })
			);
		},
		async delete(keys) {
			// DeleteObjects は 1 回に 1,000 件まで
			for (let i = 0; i < keys.length; i += 1000) {
				await client.send(
					new s3.DeleteObjectsCommand({
						Bucket: bucket,
						Delete: { Objects: keys.slice(i, i + 1000).map((Key) => ({ Key })) }
					})
				);
			}
		},
		close: async () => client.destroy()
	};
}

/** `items` を最大 `limit` 件ずつ並列に処理する。 */
async function pool<T>(items: T[], limit: number, task: (item: T) => Promise<void>) {
	let next = 0;
	const worker = async () => {
		while (next < items.length) await task(items[next++]);
	};
	await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
}

async function main() {
	const { values } = parseArgs({
		options: {
			area: { type: 'string', default: 'hokkaido' },
			local: { type: 'boolean', default: false },
			prune: { type: 'boolean', default: false },
			'dry-run': { type: 'boolean', default: false }
		}
	});
	const dryRun = values['dry-run'];
	const files = await collect(values.area);
	const store = values.local ? await localStore() : await remoteStore();
	try {
		const existing = await store.list();
		const started = performance.now();
		let uploaded = 0;
		let bytes = 0;
		await pool(files, CONCURRENCY, async ({ key, path }) => {
			const body = new Uint8Array(await readFile(path));
			const md5 = createHash('md5').update(body).digest('hex');
			if (existing.get(key) === md5) return;
			if (!dryRun) await store.put(key, body, contentType(key));
			uploaded += 1;
			bytes += body.byteLength;
		});
		const mb = (bytes / 1024 / 1024).toFixed(1);
		const seconds = ((performance.now() - started) / 1000).toFixed(1);
		console.log(
			`${dryRun ? '（試行）' : ''}${files.length} ファイルのうち ${uploaded} ファイル（${mb} MB）を送信（${seconds} 秒）`
		);

		if (values.prune) {
			const keep = new Set(files.map((f) => f.key));
			const stale = [...existing.keys()].filter((key) => !keep.has(key));
			if (!dryRun) await store.delete(stale);
			console.log(`${dryRun ? '（試行）' : ''}古いオブジェクト ${stale.length} 件を削除`);
		}
	} finally {
		await store.close();
	}
}

await main();
