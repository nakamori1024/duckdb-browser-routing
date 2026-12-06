import * as duckdb from '@duckdb/duckdb-wasm';
import ehWasm from '@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url';
import ehWorker from '@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url';
import mvpWasm from '@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url';
import mvpWorker from '@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url';

// WASM 本体とワーカーは自前で配信する（CDN に依存しない）。
// duckrouting などの拡張は extensions.duckdb.org から取得される。
const BUNDLES: duckdb.DuckDBBundles = {
	mvp: { mainModule: mvpWasm, mainWorker: mvpWorker },
	eh: { mainModule: ehWasm, mainWorker: ehWorker }
};

export interface DuckDB {
	db: duckdb.AsyncDuckDB;
	conn: duckdb.AsyncDuckDBConnection;
}

/** DuckDB-WASM を起動し、duckrouting を読み込む。 */
export async function initDuckDB(onStep?: (step: string, ms: number) => void): Promise<DuckDB> {
	let t = performance.now();
	const lap = (step: string) => {
		const now = performance.now();
		onStep?.(step, now - t);
		t = now;
	};

	const bundle = await duckdb.selectBundle(BUNDLES);
	const worker = new Worker(bundle.mainWorker!);
	const db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), worker);
	await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
	const conn = await db.connect();
	lap('DuckDB の起動');

	await conn.query('INSTALL duckrouting FROM community; LOAD duckrouting;');
	lap('duckrouting の読み込み');

	return { db, conn };
}
