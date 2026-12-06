<script lang="ts">
	import * as maplibregl from 'maplibre-gl';
	// MapLibre 6 は自分のワーカーを相対パスで読み込むが、本番ビルドでバンドルされると
	// パスがずれて読み込めなくなる。Vite にワーカーとしてビルドさせ、その URL を渡す
	import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
	import type { Feature, FeatureCollection, LineString, Polygon } from 'geojson';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { onMount } from 'svelte';
	import { initDuckDB } from '#lib/duckdb.ts';
	import type { LngLat } from '#lib/geometry.ts';
	import { Router, type LoadStats, type Node, type RouteResult } from '#lib/router.ts';
	import { tileBounds } from '#lib/tiles.ts';

	const AREA = 'hokkaido';
	const CENTER: LngLat = [141.3508, 43.0687];
	/** 細かい道路を読み込む範囲（メートル）。経路が見つからなければ順に広げる */
	const RADII = [1000, 3000, 9000];
	const MAP_STYLE =
		(import.meta.env.VITE_MAP_STYLE as string | undefined) ||
		'https://tiles.openfreemap.org/styles/positron';

	let container: HTMLDivElement;
	let router = $state<Router | null>(null);
	let logs = $state<string[]>([]);
	let message = $state('準備中…');
	let result = $state<RouteResult | null>(null);
	let busy = false;

	let map: maplibregl.Map;
	let start: { point: LngLat; node: Node } | null = null;
	const markers: maplibregl.Marker[] = [];

	function log(text: string) {
		logs = [...logs, text];
	}

	const ms = (value: number) => `${Math.round(value).toLocaleString()} ms`;
	const kb = (bytes: number) => `${Math.round(bytes / 1024).toLocaleString()} KB`;
	const loaded = (s: LoadStats) =>
		s.files === 0 ? '追加なし' : `${s.files} ファイル、${kb(s.bytes)}、${ms(s.elapsed)}`;

	onMount(() => {
		maplibregl.setWorkerUrl(maplibreWorkerUrl);
		map = new maplibregl.Map({
			container,
			style: MAP_STYLE,
			center: CENTER,
			zoom: 12,
			attributionControl: {
				customAttribution:
					'道路: <a href="https://overturemaps.org" target="_blank">Overture Maps Foundation</a>'
			}
		});
		map.on('load', () => {
			map.addSource('tiles', { type: 'geojson', data: emptyCollection() });
			map.addLayer({
				id: 'tiles',
				type: 'line',
				source: 'tiles',
				paint: { 'line-color': '#f97316', 'line-width': 1, 'line-opacity': 0.6 }
			});
			map.addSource('route', { type: 'geojson', data: emptyLine() });
			map.addLayer({
				id: 'route',
				type: 'line',
				source: 'route',
				layout: { 'line-cap': 'round', 'line-join': 'round' },
				paint: { 'line-color': '#2563eb', 'line-width': 6, 'line-opacity': 0.85 }
			});
		});
		map.on('click', (e) => void onClick([e.lngLat.lng, e.lngLat.lat]));
		// 開発中は、計測のためにブラウザのコンソールから地図を操作できるようにする
		if (import.meta.env.DEV) Object.assign(window, { map });

		void setup();
		return () => map.remove();
	});

	async function setup() {
		try {
			const duck = await initDuckDB((step, elapsed) => log(`${step}: ${ms(elapsed)}`));
			const opened = await Router.open(duck, `data/${AREA}/tiled`);
			log(
				`主要道路の読み込み: ${loaded(opened.stats)}（エッジ ${opened.router.manifest.major.edgeCount.toLocaleString()} 本）`
			);
			router = opened.router;
			message = '出発地をクリックしてください';
		} catch (error) {
			console.error(error);
			message = `読み込みに失敗しました: ${error instanceof Error ? error.message : String(error)}`;
		}
	}

	async function onClick(point: LngLat) {
		if (!router || busy) return;
		busy = true;
		try {
			if (start === null) {
				reset();
				const node = await pick(router, point, '出発地');
				if (!node) return;
				start = { point, node };
				addMarker(node, '#16a34a');
				message = '目的地をクリックしてください';
				return;
			}
			const node = await pick(router, point, '目的地');
			if (!node) return;
			addMarker(node, '#dc2626');
			await search(router, start, { point, node });
			start = null;
		} catch (error) {
			console.error(error);
			message = `エラー: ${error instanceof Error ? error.message : String(error)}`;
			start = null;
		} finally {
			busy = false;
		}
	}

	/** 地点の周りの細かい道路を読み込んで、一番近いノードを返す。 */
	async function pick(r: Router, point: LngLat, label: string): Promise<Node | null> {
		message = `${label}の周りの道路を読み込み中…`;
		const stats = await r.loadAround([point], RADII[0]);
		log(`${label}の周りの道路: ${loaded(stats)}`);
		showTiles(r);
		const node = await r.nearestNode(point);
		if (!node) message = '近くに道路がありません';
		return node;
	}

	async function search(
		r: Router,
		from: { point: LngLat; node: Node },
		to: { point: LngLat; node: Node }
	) {
		message = '探索中…';
		for (const [i, radius] of RADII.entries()) {
			if (i > 0) {
				const stats = await r.loadAround([from.point, to.point], radius);
				log(`経路なし → 周り ${radius / 1000} km に広げる: ${loaded(stats)}`);
				showTiles(r);
			}
			const route = await r.route(from.node.id, to.node.id);
			if (route) {
				result = route;
				setLine(route.line);
				fitLine(route.line);
				log(
					`経路探索: ${ms(route.elapsed)}（エッジ ${route.graphEdges.toLocaleString()} 本から、${(route.distance / 1000).toFixed(2)} km）`
				);
				log(`経路の座標: ${loaded(route.coords)}`);
				message = 'クリックで新しい出発地を選べます';
				return;
			}
		}
		message = '経路が見つかりませんでした。クリックでやり直せます';
	}

	function addMarker(node: Node, color: string) {
		markers.push(new maplibregl.Marker({ color }).setLngLat([node.lon, node.lat]).addTo(map));
	}

	function reset() {
		markers.splice(0).forEach((m) => m.remove());
		setLine([]);
		result = null;
	}

	function emptyLine(): Feature<LineString> {
		return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [] } };
	}

	function emptyCollection(): FeatureCollection<Polygon> {
		return { type: 'FeatureCollection', features: [] };
	}

	function setLine(coordinates: LngLat[]) {
		const source = map.getSource<maplibregl.GeoJSONSource>('route');
		void source?.setData({ ...emptyLine(), geometry: { type: 'LineString', coordinates } });
	}

	/** 経路の全体が見えるように地図を動かす。 */
	function fitLine(line: LngLat[]) {
		const bounds = new maplibregl.LngLatBounds();
		for (const point of line) bounds.extend(point);
		map.fitBounds(bounds, {
			padding: { top: 40, bottom: 40, right: 40, left: innerWidth > 640 ? 360 : 40 },
			maxZoom: 15
		});
	}

	/** 読み込み済みの細かい道路のタイルの範囲を地図に表示する。 */
	function showTiles(r: Router) {
		const features = r.tiles.map(([z, x, y]): Feature<Polygon> => {
			const [xmin, ymin, xmax, ymax] = tileBounds(z, x, y);
			const ring = [
				[xmin, ymin],
				[xmax, ymin],
				[xmax, ymax],
				[xmin, ymax],
				[xmin, ymin]
			];
			return {
				type: 'Feature',
				properties: {},
				geometry: { type: 'Polygon', coordinates: [ring] }
			};
		});
		const source = map.getSource<maplibregl.GeoJSONSource>('tiles');
		void source?.setData({ type: 'FeatureCollection', features });
	}
</script>

<svelte:head>
	<title>DuckDB-WASM で経路探索</title>
</svelte:head>

<div class="relative h-dvh w-full">
	<div bind:this={container} class="h-full w-full"></div>

	<aside
		class="absolute top-3 left-3 w-80 max-w-[calc(100%-1.5rem)] rounded-lg bg-white/95 p-4 text-sm shadow-lg"
	>
		<h1 class="mb-2 text-base font-bold">DuckDB-WASM で経路探索</h1>
		<p class="mb-3 font-medium">{message}</p>
		{#if result}
			<p class="mb-3 text-lg font-bold">{(result.distance / 1000).toFixed(2)} km</p>
		{/if}
		<ul class="space-y-1 text-xs text-gray-600">
			{#each logs as line, i (i)}
				<li>{line}</li>
			{/each}
		</ul>
	</aside>
</div>
