"""
Build the complete OpenStreetMap Road Graph, Real Places Gazetteer,
and Precomputed Road Distance/ETA Matrix for Visakhapatnam & Vizianagaram Districts (AP, India).
Uses tiled downloading with retries & OSMnx caching to reliably handle Overpass limits.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
import osmnx as ox


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

GRAPH_PATH = DATA_DIR / "ap_vizag_vzm_drive.graphml"
PARTIAL_GRAPH_PATH = DATA_DIR / "ap_vizag_vzm_partial.graphml"
PLACES_PATH = DATA_DIR / "ap_places_gazetteer.json"
STREETS_PATH = DATA_DIR / "ap_streets_index.json"
MATRIX_PATH = DATA_DIR / "ap_hub_matrix.json"

HIGHWAY_DEFAULT_SPEED_KPH = {
    "motorway": 75.0,
    "motorway_link": 55.0,
    "trunk": 68.0,
    "trunk_link": 50.0,
    "primary": 54.0,
    "primary_link": 42.0,
    "secondary": 44.0,
    "secondary_link": 36.0,
    "tertiary": 36.0,
    "tertiary_link": 30.0,
    "unclassified": 30.0,
    "residential": 28.0,
    "living_street": 22.0,
}


def _clean_str(val: Any) -> str:
    if isinstance(val, list):
        val = val[0] if val else ""
    if val is None or (isinstance(val, float) and val != val):
        return ""
    return str(val).strip()


def _configure_osmnx(mirror_url: str = "https://overpass.openstreetmap.fr/api") -> None:
    ox.settings.requests_timeout = 90
    ox.settings.use_cache = True
    ox.settings.log_console = False
    ox.settings.overpass_url = mirror_url
    ox.settings.http_user_agent = "AP108EmergencyDispatch/1.0 (educational-hackathon)"
    ox.settings.overpass_rate_limit = False
    ox.settings.max_query_area_size = 50_000_000_000


def _fetch_bbox_graph_retry(
    bbox: Tuple[float, float, float, float],
    custom_filter: Optional[str] = None,
    network_type: Optional[str] = None,
    retries: int = 3,
) -> Optional[nx.MultiDiGraph]:
    mirrors = [
        "https://overpass.openstreetmap.fr/api",
        "https://overpass.openstreetmap.fr/api",
        "https://overpass-api.de/api",
    ]
    for attempt in range(retries):
        _configure_osmnx(mirrors[attempt % len(mirrors)])
        try:
            kwargs: Dict[str, Any] = {"simplify": True}
            if custom_filter:
                kwargs["custom_filter"] = custom_filter
            elif network_type:
                kwargs["network_type"] = network_type
            try:
                return ox.graph_from_bbox(bbox=bbox, **kwargs)
            except TypeError:
                west, south, east, north = bbox
                return ox.graph_from_bbox(north, south, east, west, **kwargs)
        except Exception as exc:
            err_msg = str(exc)
            if "No data elements" in err_msg or "Found no graph nodes" in err_msg:
                return None
            print(f"     Retry {attempt + 1}/{retries} after error: {type(exc).__name__}: {err_msg[:90]}", flush=True)
            time.sleep(2.0 * (attempt + 1))
    return None


def _fetch_point_graph_retry(
    pt: Tuple[float, float], dist_m: int, network_type: str = "drive", retries: int = 3
) -> Optional[nx.MultiDiGraph]:
    mirrors = [
        "https://overpass.openstreetmap.fr/api",
        "https://overpass.openstreetmap.fr/api",
        "https://overpass-api.de/api",
    ]
    for attempt in range(retries):
        _configure_osmnx(mirrors[attempt % len(mirrors)])
        try:
            return ox.graph_from_point(pt, dist=dist_m, network_type=network_type, simplify=True)
        except Exception as exc:
            print(f"     Retry {attempt + 1}/{retries} ({pt}): {type(exc).__name__}: {str(exc)[:90]}", flush=True)
            time.sleep(2.0 * (attempt + 1))
    return None


def _fetch_features_bbox_retry(bbox: Tuple[float, float, float, float], tags: Dict, retries: int = 2) -> Any:
    for attempt in range(retries):
        _configure_osmnx("https://overpass.openstreetmap.fr/api")
        try:
            try:
                return ox.features_from_bbox(bbox=bbox, tags=tags)
            except TypeError:
                west, south, east, north = bbox
                return ox.features_from_bbox(north, south, east, west, tags=tags)
        except Exception as exc:
            if "No matching features" in str(exc):
                return None
            time.sleep(1.5)
    return None


def build_road_graph() -> nx.MultiDiGraph:
    backbone_filter = (
        '["highway"~"motorway|trunk|primary|secondary|tertiary|'
        'motorway_link|trunk_link|primary_link|secondary_link|tertiary_link"]'
    )

    # Tiled grid (~0.26 deg x 0.28 deg) covering Visakhapatnam + Vizianagaram districts
    lon_edges = [82.98, 83.24, 83.50, 83.76]
    lat_edges = [17.54, 17.82, 18.10, 18.38, 18.66]

    print("[1/4] Downloading tiled district highway & arterial network (Visakhapatnam + Vizianagaram)...", flush=True)
    composed: Optional[nx.MultiDiGraph] = None

    tiles: List[Tuple[float, float, float, float]] = []
    for i in range(len(lon_edges) - 1):
        for j in range(len(lat_edges) - 1):
            w, e = lon_edges[i], lon_edges[i + 1]
            s, n = lat_edges[j], lat_edges[j + 1]
            # Skip deep Bay of Bengal ocean-only tile (southeast corner)
            if w >= 83.50 and n <= 17.82:
                continue
            tiles.append((w, s, e, n))

    for idx, bbox in enumerate(tiles, start=1):
        t0 = time.perf_counter()
        print(f"   Tile {idx}/{len(tiles)} {bbox}...", flush=True)
        g_tile = _fetch_bbox_graph_retry(bbox, custom_filter=backbone_filter)
        if g_tile is not None and len(g_tile.nodes) > 0:
            composed = g_tile if composed is None else nx.compose(composed, g_tile)
            print(f"     +{len(g_tile.nodes)} nodes, +{len(g_tile.edges)} edges ({time.perf_counter()-t0:.1f}s)", flush=True)
        else:
            print(f"     (empty/skipped in {time.perf_counter()-t0:.1f}s)", flush=True)
        time.sleep(0.8)

    if composed is None:
        raise RuntimeError("Failed to download any road network tiles from Overpass.")

    # Save intermediate backbone checkpoint
    ox.save_graphml(composed, PARTIAL_GRAPH_PATH)
    print(f"   Saved arterial backbone checkpoint ({len(composed.nodes)} nodes).", flush=True)

    # Dense urban/corridor street networks around key emergency hubs
    urban_centers = [
        ("KGH / Jagadamba / MVP South", (17.718, 83.310), 4200),
        ("NAD / Airport / MVP North", (17.746, 83.245), 4200),
        ("Gajuwaka / Industrial Zone", (17.688, 83.208), 4000),
        ("Madhurawada / Rushikonda (NH-16)", (17.812, 83.356), 4000),
        ("Dakamarri / Raghu Engg / Tagarapuvalasa", (17.952, 83.422), 4500),
        ("Bheemili Coastal Town", (17.890, 83.450), 3000),
        ("Pendurthi / Kothavalasa", (17.845, 83.198), 4500),
        ("Vizianagaram Town & GGH", (18.112, 83.402), 4500),
        ("Bhogapuram NH-16", (18.028, 83.495), 3000),
        ("Nellimarla / Bobbili / S.Kota Connectors", (18.155, 83.442), 2500),
    ]

    for label, pt, dist_m in urban_centers:
        ts = time.perf_counter()
        print(f"   Dense urban streets: {label} (r={dist_m}m)...", flush=True)
        g_sub = _fetch_point_graph_retry(pt, dist_m, network_type="drive")
        if g_sub is not None:
            composed = nx.compose(composed, g_sub)
            print(f"     +{len(g_sub.nodes)} nodes ({time.perf_counter()-ts:.1f}s)", flush=True)
        time.sleep(0.8)

    composed = ox.truncate.largest_component(composed, strongly=False)
    print(f"   Connected road graph ready: {len(composed.nodes)} nodes, {len(composed.edges)} edges", flush=True)

    # Annotate emergency travel speeds & times on every edge
    for _, _, _, data in composed.edges(keys=True, data=True):
        length_m = float(data.get("length", 50.0))
        hw = _clean_str(data.get("highway", "unclassified")).lower()
        speed_kph = HIGHWAY_DEFAULT_SPEED_KPH.get(hw, 32.0)

        ms_raw = _clean_str(data.get("maxspeed", ""))
        if ms_raw:
            try:
                parsed = float(ms_raw.split()[0])
                if "mph" in ms_raw.lower():
                    parsed *= 1.60934
                speed_kph = max(22.0, min(85.0, parsed * 1.1))
            except (ValueError, IndexError):
                pass

        data["emg_speed_kph"] = round(speed_kph, 1)
        data["emg_time_s"] = round(length_m / (speed_kph * 1000.0 / 3600.0), 3)

    ox.save_graphml(composed, GRAPH_PATH)
    if PARTIAL_GRAPH_PATH.exists():
        PARTIAL_GRAPH_PATH.unlink()
    print(f"   Saved final road graph to {GRAPH_PATH}", flush=True)
    return composed


def extract_real_places(g: nx.MultiDiGraph) -> Tuple[List[Dict], List[Dict]]:
    print("[2/4] Extracting real hospitals, fire stations, colleges, towns & landmarks from OpenStreetMap...", flush=True)

    feature_boxes = [
        ("Visakhapatnam Metro & South", (82.98, 17.54, 83.50, 17.98)),
        ("Inter-District & South Vizianagaram", (83.10, 17.90, 83.68, 18.28)),
        ("North Vizianagaram", (83.22, 18.25, 83.76, 18.66)),
    ]
    tag_groups = [
        {"amenity": ["hospital", "fire_station", "police", "university", "college"]},
        {"place": ["city", "town", "suburb", "neighbourhood", "locality", "village"]},
        {"railway": ["station"], "aeroway": ["aerodrome"]},
    ]

    places: List[Dict] = []
    seen_keys = set()

    for bbox_label, bbox in feature_boxes:
        for tags in tag_groups:
            gdf = _fetch_features_bbox_retry(bbox, tags)
            if gdf is None or len(gdf) == 0:
                continue
            added_here = 0
            for idx, row in gdf.iterrows():
                name = _clean_str(row.get("name"))
                if not name or len(name) < 2:
                    continue
                geom = row.geometry
                if geom is None:
                    continue
                centroid = geom.centroid
                lat, lon = round(float(centroid.y), 6), round(float(centroid.x), 6)

                category = (
                    _clean_str(row.get("amenity"))
                    or _clean_str(row.get("place"))
                    or _clean_str(row.get("railway"))
                    or _clean_str(row.get("aeroway"))
                    or "landmark"
                )
                dedup_key = (name.lower(), category.lower())
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                district = "Vizianagaram" if (lat >= 17.96 or (lon >= 83.46 and lat >= 17.92)) else "Visakhapatnam"
                places.append(
                    {
                        "osm_id": str(idx),
                        "name": name,
                        "category": category,
                        "district": district,
                        "lat": lat,
                        "lon": lon,
                    }
                )
                added_here += 1
            print(f"   {bbox_label} ({list(tags.keys())[0]}): +{added_here} places", flush=True)
            time.sleep(0.5)

    # Curated verified AP hubs/anchors to guarantee exact hub coverage & naming
    curated_anchors = [
        {"name": "Raghu Engineering College (Dakamarri)", "category": "college", "district": "Visakhapatnam", "lat": 17.9682, "lon": 83.4126},
        {"name": "King George Hospital (KGH)", "category": "hospital", "district": "Visakhapatnam", "lat": 17.7107, "lon": 83.3065},
        {"name": "Jagadamba Junction", "category": "locality", "district": "Visakhapatnam", "lat": 17.7131, "lon": 83.3017},
        {"name": "MVP Colony", "category": "suburb", "district": "Visakhapatnam", "lat": 17.7445, "lon": 83.3374},
        {"name": "NAD Junction", "category": "locality", "district": "Visakhapatnam", "lat": 17.7455, "lon": 83.2314},
        {"name": "Gajuwaka Junction", "category": "suburb", "district": "Visakhapatnam", "lat": 17.6904, "lon": 83.2089},
        {"name": "Madhurawada (NH-16)", "category": "suburb", "district": "Visakhapatnam", "lat": 17.8135, "lon": 83.3563},
        {"name": "Rushikonda", "category": "locality", "district": "Visakhapatnam", "lat": 17.7824, "lon": 83.3854},
        {"name": "Bheemili (Bheemunipatnam)", "category": "town", "district": "Visakhapatnam", "lat": 17.8902, "lon": 83.4526},
        {"name": "Tagarapuvalasa Bridge (NH-16)", "category": "locality", "district": "Visakhapatnam", "lat": 17.9347, "lon": 83.4375},
        {"name": "Pendurthi", "category": "town", "district": "Visakhapatnam", "lat": 17.8012, "lon": 83.2064},
        {"name": "Sabbavaram", "category": "town", "district": "Visakhapatnam", "lat": 17.7885, "lon": 83.1129},
        {"name": "Vizianagaram Government General Hospital (GGH)", "category": "hospital", "district": "Vizianagaram", "lat": 18.1066, "lon": 83.4048},
        {"name": "Vizianagaram RTC Complex / Fort", "category": "town", "district": "Vizianagaram", "lat": 18.1124, "lon": 83.3956},
        {"name": "Bhogapuram (NH-16 Corridor)", "category": "town", "district": "Vizianagaram", "lat": 18.0279, "lon": 83.4955},
        {"name": "Kothavalasa", "category": "town", "district": "Vizianagaram", "lat": 17.8907, "lon": 83.1922},
        {"name": "Nellimarla", "category": "town", "district": "Vizianagaram", "lat": 18.1558, "lon": 83.4423},
        {"name": "Srungavarapukota (S.Kota)", "category": "town", "district": "Vizianagaram", "lat": 18.1127, "lon": 83.1419},
        {"name": "Gajapathinagaram", "category": "town", "district": "Vizianagaram", "lat": 18.2827, "lon": 83.3374},
        {"name": "Cheepurupalli", "category": "town", "district": "Vizianagaram", "lat": 18.3037, "lon": 83.5701},
        {"name": "Bobbili", "category": "town", "district": "Vizianagaram", "lat": 18.5736, "lon": 83.3596},
    ]

    for anc in curated_anchors:
        if not any(p["name"].lower() == anc["name"].lower() for p in places):
            places.append({"osm_id": "curated_anchor", **anc})

    nearest_nodes = ox.nearest_nodes(g, X=[p["lon"] for p in places], Y=[p["lat"] for p in places])
    for p, nid in zip(places, nearest_nodes):
        p["nearest_node"] = int(nid)

    PLACES_PATH.write_text(json.dumps(places, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"   Saved {len(places)} real places/landmarks to {PLACES_PATH}", flush=True)

    print("[3/4] Extracting named roads & highways index from graph...", flush=True)
    street_accum: Dict[str, List[Tuple[float, float]]] = {}
    for u, v, _, data in g.edges(keys=True, data=True):
        raw_name = data.get("name")
        if not raw_name:
            continue
        names = raw_name if isinstance(raw_name, list) else [raw_name]
        uy, ux = float(g.nodes[u]["y"]), float(g.nodes[u]["x"])
        vy, vx = float(g.nodes[v]["y"]), float(g.nodes[v]["x"])
        mid = (round((uy + vy) / 2.0, 6), round((ux + vx) / 2.0, 6))
        for nm in names:
            s = str(nm).strip()
            if len(s) >= 3:
                street_accum.setdefault(s, []).append(mid)

    streets = [{"name": sname, "lat": pts[len(pts) // 2][0], "lon": pts[len(pts) // 2][1]} for sname, pts in street_accum.items()]
    if streets:
        s_nodes = ox.nearest_nodes(g, X=[s["lon"] for s in streets], Y=[s["lat"] for s in streets])
        for s, nid in zip(streets, s_nodes):
            s["nearest_node"] = int(nid)

    STREETS_PATH.write_text(json.dumps(streets, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"   Saved {len(streets)} named streets/highways to {STREETS_PATH}", flush=True)
    return places, streets


def build_hub_distance_matrix(g: nx.MultiDiGraph, places: List[Dict]) -> None:
    print("[4/4] Computing real shortest-path road distances & ETAs between key AP hubs...", flush=True)
    hub_names = [
        "King George Hospital (KGH)",
        "MVP Colony",
        "NAD Junction",
        "Gajuwaka Junction",
        "Madhurawada (NH-16)",
        "Bheemili (Bheemunipatnam)",
        "Tagarapuvalasa Bridge (NH-16)",
        "Raghu Engineering College (Dakamarri)",
        "Pendurthi",
        "Kothavalasa",
        "Bhogapuram (NH-16 Corridor)",
        "Vizianagaram Government General Hospital (GGH)",
        "Nellimarla",
        "Srungavarapukota (S.Kota)",
        "Gajapathinagaram",
        "Cheepurupalli",
        "Bobbili",
    ]
    hub_map = {name: next((p for p in places if p["name"] == name), None) for name in hub_names}
    hub_map = {k: v for k, v in hub_map.items() if v is not None}

    matrix: Dict[str, Dict[str, Dict[str, float]]] = {}
    for src_name, src in hub_map.items():
        matrix[src_name] = {}
        try:
            lengths, paths = nx.single_source_dijkstra(g, src["nearest_node"], weight="emg_time_s")
        except Exception:
            continue
        for dst_name, dst in hub_map.items():
            if src_name == dst_name:
                matrix[src_name][dst_name] = {"distance_km": 0.0, "eta_min": 0.0}
                continue
            dst_node = dst["nearest_node"]
            if dst_node not in paths:
                continue
            path = paths[dst_node]
            dist_m = 0.0
            for a, b in zip(path[:-1], path[1:]):
                edata = g.get_edge_data(a, b)
                best = min(edata.values(), key=lambda d: float(d.get("emg_time_s", 1e9)))
                dist_m += float(best.get("length", 0.0))
            matrix[src_name][dst_name] = {
                "distance_km": round(dist_m / 1000.0, 2),
                "eta_min": round(float(lengths[dst_node]) / 60.0, 2),
            }

    MATRIX_PATH.write_text(json.dumps(matrix, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"   Saved verified hub-to-hub matrix ({len(matrix)} hubs) to {MATRIX_PATH}", flush=True)

    sample_pairs = [
        ("King George Hospital (KGH)", "Raghu Engineering College (Dakamarri)"),
        ("Madhurawada (NH-16)", "Raghu Engineering College (Dakamarri)"),
        ("Vizianagaram Government General Hospital (GGH)", "Raghu Engineering College (Dakamarri)"),
        ("Gajuwaka Junction", "Vizianagaram Government General Hospital (GGH)"),
        ("Vizianagaram Government General Hospital (GGH)", "Bobbili"),
        ("Pendurthi", "Kothavalasa"),
    ]
    print("\n   Sample Real Road Distances & Emergency ETAs:", flush=True)
    for a, b in sample_pairs:
        info = matrix.get(a, {}).get(b)
        if info:
            print(f"     {a} -> {b}: {info['distance_km']} km ({info['eta_min']} min)", flush=True)


if __name__ == "__main__":
    graph = build_road_graph()
    places_list, _ = extract_real_places(graph)
    build_hub_distance_matrix(graph, places_list)
