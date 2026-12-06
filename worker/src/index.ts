import { cacheControl, contentType, objectKey } from './files.ts';

/**
 * R2 に置いたサイトと道路データを返す Worker。
 *
 * R2 の公開用アドレス（r2.dev）はテスト用で、`/` で index.html を返すこともできないので、
 * workers.dev のアドレスでこの Worker を動かし、R2 のファイルを返す。
 */
export default {
	async fetch(request, env): Promise<Response> {
		if (request.method !== 'GET' && request.method !== 'HEAD') {
			return new Response('Method Not Allowed', { status: 405, headers: { allow: 'GET, HEAD' } });
		}
		const key = objectKey(new URL(request.url).pathname);
		if (key === null) return notFound();

		const object = await env.BUCKET.get(key, { onlyIf: request.headers });
		if (object === null) return notFound();

		const headers = new Headers();
		object.writeHttpMetadata(headers);
		headers.set('etag', object.httpEtag);
		headers.set('content-type', contentType(key));
		headers.set('cache-control', cacheControl(key));

		// 条件付きリクエストの条件に合わなかった（本文がない）
		if (!('body' in object)) {
			const status = request.headers.has('if-none-match') ? 304 : 412;
			return new Response(null, { status, headers });
		}
		headers.set('content-length', String(object.size));
		return new Response(request.method === 'HEAD' ? null : object.body, { headers });
	}
} satisfies ExportedHandler<Env>;

function notFound(): Response {
	return new Response('Not Found', {
		status: 404,
		headers: { 'content-type': 'text/plain; charset=utf-8' }
	});
}
