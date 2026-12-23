from __future__ import annotations

import math
import pickle
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import networkx as nx
import numpy as np
from scipy.spatial import cKDTree

from .ap_geocoder import haversine_km


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
GRAPH_PATH = DATA_DIR / "ap_vizag_vzm_drive.graphml"
PKL_PATH = DATA_DIR / "ap_vizag_vzm_drive.pkl"

EMERGENCY_AVG_SPEED_KMH = 44.0
ROAD_TORTUOSITY = 1.26


class APRoadRouter:
    """Offline shortest-path router backed by the 37,511-node Visakhapatnam & Vizianagaram OSM graph."""

    def __init__(self) -> None:
        self.graph: Optional[nx.MultiDiGraph] = None
        self.node_ids: List[int] = []
        self.node_coords: Dict[int, Tuple[float, float]] = {}
        self.kdtree: Optional[cKDTree] = None
        self.using_osm_graph: bool = False
        self._load_graph()

    def _load_graph(self) -> None:
        if not PKL_PATH.exists() and not GRAPH_PATH.exists():
            return
        try:
            if PKL_PATH.exists():
                with PKL_PATH.open("rb") as f:
                    g = pickle.load(f)
            else:
                import osmnx as ox  # type: ignore

                g = ox.load_graphml(GRAPH_PATH)
                for _, _, _, data in g.edges(keys=True, data=True):
                    if "emg_time_s" in data:
                        data["emg_time_s"] = float(data["emg_time_s"])
                    else:
                        length_m = float(data.get("length", 50.0))
                        data["emg_time_s"] = length_m / (42.0 * 1000.0 / 3600.0)
                    data["length"] = float(data.get("length", 50.0))
                with PKL_PATH.open("wb") as f:
                    pickle.dump(g, f, protocol=pickle.HIGHEST_PROTOCOL)

            self.graph = g
            self.node_ids = list(g.nodes())
            self.node_coords = {
                nid: (float(attrs["y"]), float(attrs["x"]))
                for nid, attrs in g.nodes(data=True)
            }
            # Scaled equirectangular coordinates at ~18 deg N for fast KD-tree nearest-node lookup
            cos_lat = math.cos(math.radians(17.9))
            pts = np.array(
                [[self.node_coords[nid][0], self.node_coords[nid][1] * cos_lat] for nid in self.node_ids],
                dtype=np.float64,
            )
            self.kdtree = cKDTree(pts)
            self.using_osm_graph = True
        except Exception:
            self.graph = None
            self.kdtree = None
            self.using_osm_graph = False

    @lru_cache(maxsize=4096)
    def _nearest_node(self, lat_r: float, lon_r: float) -> Optional[int]:
        if not self.kdtree or not self.node_ids:
            return None
        cos_lat = math.cos(math.radians(17.9))
        _, idx = self.kdtree.query([lat_r, lon_r * cos_lat])
        nid = self.node_ids[int(idx)]
        ny, nx_lon = self.node_coords[nid]
        if haversine_km(lat_r, lon_r, ny, nx_lon) <= 10.0:
            return nid
        return None

    @lru_cache(maxsize=16384)
    def _shortest_path_cached(
        self, u: int, v: int
    ) -> Optional[Tuple[float, float, Tuple[Tuple[float, float], ...]]]:
        if not self.graph:
            return None
        try:
            def _heuristic(a: int, b: int) -> float:
                ay, ax = self.node_coords[a]
                by, bx = self.node_coords[b]
                # Admissible lower bound: straight-line km at max 85 km/h in seconds
                return haversine_km(ay, ax, by, bx) * 3600.0 / 85.0

            path = nx.astar_path(self.graph, u, v, heuristic=_heuristic, weight="emg_time_s")
            dist_m = 0.0
            time_s = 0.0
            for a, b in zip(path[:-1], path[1:]):
                edge_dict = self.graph.get_edge_data(a, b)
                best_edge = min(edge_dict.values(), key=lambda d: float(d.get("emg_time_s", 1e9)))
                dist_m += float(best_edge.get("length", 0.0))
                time_s += float(best_edge.get("emg_time_s", 0.0))

            step = max(1, len(path) // 28)
            sampled = [self.node_coords[nid] for nid in path[::step]]
            if self.node_coords[path[-1]] != sampled[-1]:
                sampled.append(self.node_coords[path[-1]])
            return round(dist_m / 1000.0, 2), round(time_s / 60.0, 2), tuple(sampled)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    def route(
        self, lat1: float, lon1: float, lat2: float, lon2: float
    ) -> Tuple[float, float, List[List[float]]]:
        """Return (road_distance_km, eta_min, polyline_coords) between two AP coordinates."""
        if abs(lat1 - lat2) < 1e-5 and abs(lon1 - lon2) < 1e-5:
            return 0.0, 0.0, [[lat1, lon1], [lat2, lon2]]

        if self.using_osm_graph:
            u = self._nearest_node(round(lat1, 5), round(lon1, 5))
            v = self._nearest_node(round(lat2, 5), round(lon2, 5))
            if u is not None and v is not None:
                res = self._shortest_path_cached(u, v)
                if res is not None:
                    d_km, eta_m, pts = res
                    coords = [[round(lat1, 6), round(lon1, 6)]]
                    coords.extend([[round(p[0], 6), round(p[1], 6)] for p in pts])
                    coords.append([round(lat2, 6), round(lon2, 6)])
                    return max(0.2, d_km), max(0.5, eta_m + 0.5), coords

        air_km = haversine_km(lat1, lon1, lat2, lon2)
        road_km = round(max(0.2, air_km * ROAD_TORTUOSITY), 2)
        eta_min = round(max(0.6, (road_km / EMERGENCY_AVG_SPEED_KMH) * 60.0 + 0.5), 2)
        mid_lat = round(lat1 + (lat2 - lat1) * 0.55, 6)
        mid_lon = round(lon1 + (lon2 - lon1) * 0.45, 6)
        return road_km, eta_min, [
            [round(lat1, 6), round(lon1, 6)],
            [mid_lat, round(lon1, 6)],
            [round(lat2, 6), round(lon2, 6)],
        ]


router = APRoadRouter()
