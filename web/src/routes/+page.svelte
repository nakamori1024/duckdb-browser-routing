<script lang="ts">
	import * as maplibregl from 'maplibre-gl';
	import type { Feature, LineString } from 'geojson';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import { onMount } from 'svelte';
	import { initDuckDB } from '#lib/duckdb.ts';
	import type { LngLat } from '#lib/geometry.ts';
	import { Router, type Node, type RouteResult } from '#lib/router.ts';

	const AREA = 'sapporo-3km';
	const CENTER: LngLat = [141.3508, 43.0687];
	const MAP_STYLE =
		(import.meta.env.VITE_MAP_STYLE as string | undefined) ||
		'https://tiles.openfreemap.org/styles/positron';

	let container: HTMLDivElement;
	let router = $state<Router | null>(null);
	let logs = $state<string[]>([]);
	let message = $state('準備中…');
	let result = $state<RouteResult | null>(null);

	let map: maplibregl.Map;
	let start: Node | null = null;
	const markers: maplibregl.Marker[] = [];

	function log(text: string) {
		logs = [...logs, text];
	}

	const ms = (value: number) => `${Math.round(value).toLocaleString()} ms`;

	onMount(() => {
		map = new maplibregl.Map({
			container,
			style: MAP_STYLE,
			center: CENTER,
			zoom: 14,
			attributionControl: {
				customAttribution:
					'道路: <a href="https://overturemaps.org" target="_blank">Overture Maps Foundation</a>'
			}
		});
		map.on('load', () => {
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

		void setup();
		return () => map.remove();
	});

	async function setup() {
		try {
			const duck = await initDuckDB((step, elapsed) => log(`${step}: ${ms(elapsed)}`));
			const r = new Router(duck);
			const t = performance.now();
			const { edges, nodes } = await r.load(`data/${AREA}/flat`);
			log(
				`道路データの読み込み: ${ms(performance.now() - t)}（エッジ ${edges.toLocaleString()} 本、ノード ${nodes.toLocaleString()} 個）`
			);
			router = r;
			message = '出発地をクリックしてください';
		} catch (error) {
			console.error(error);
			message = `読み込みに失敗しました: ${error instanceof Error ? error.message : String(error)}`;
		}
	}

	async function onClick(point: LngLat) {
		if (!router) return;
		const node = await router.nearestNode(point);
		if (!node) return;

		if (start === null) {
			reset();
			start = node;
			addMarker(node, '#16a34a');
			message = '目的地をクリックしてください';
			return;
		}

		addMarker(node, '#dc2626');
		message = '探索中…';
		const route = await router.route(start.id, node.id);
		start = null;
		result = route;
		if (route) {
			setLine(route.line);
			log(
				`経路探索: ${ms(route.elapsed)}（${(route.distance / 1000).toFixed(2)} km、エッジ ${route.edgeCount} 本）`
			);
			message = 'クリックで新しい出発地を選べます';
		} else {
			message = '経路が見つかりませんでした。クリックでやり直せます';
		}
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

	function setLine(coordinates: LngLat[]) {
		const source = map.getSource<maplibregl.GeoJSONSource>('route');
		void source?.setData({ ...emptyLine(), geometry: { type: 'LineString', coordinates } });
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
