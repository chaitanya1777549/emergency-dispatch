# Phase 1 Technical Summary: Visakhapatnam & Vizianagaram Road Graph & Places Database

**Purpose:** This document explains to the entire team **how the real-world road network, places database, and distance matrix for Visakhapatnam & Vizianagaram (Andhra Pradesh) were built**, what tools were used, where the data came from, and how our application uses these files offline in milliseconds.

---

## 1. Where the Data Came From
* **Source:** **OpenStreetMap (OSM)** — an open, community-verified global map database.
* **Mirror Used:** `https://overpass.openstreetmap.fr/api` (chosen after testing public mirrors, as the primary `overpass-api.de` server was at capacity).
* **Geographic Coverage:** Bounding box spanning **Visakhapatnam District and Vizianagaram District** (`82.98°E–83.76°E`, `17.54°N–18.66°N`) — covering Gajuwaka, Visakhapatnam Metro, Madhurawada, Rushikonda, Bheemili, Pendurthi, Sabbavaram, Dakamarri (Raghu Engineering College), Tagarapuvalasa, Kothavalasa, Bhogapuram, Vizianagaram Town, Nellimarla, S.Kota, Gajapathinagaram, Cheepurupalli, and Bobbili.
* **Curated Hub Anchors:** Alongside raw OSM features, 21 key emergency/academic anchors (e.g., *King George Hospital (KGH)*, *Vizianagaram GGH*, *Raghu Engineering College*, *NAD Junction*, *Tagarapuvalasa Bridge*) were verified and snapped to the road network.

---

## 2. Tools & Libraries Used
| Tool | Role in Phase 1 |
|---|---|
| **Python 3.13** | Script runtime (`backend/scripts/build_ap_road_graph.py`). |
| **OSMnx** | Queries Overpass API cleanly, simplifies road intersections, and saves/loads `.graphml` street graphs. |
| **NetworkX** | Merges tiled sub-graphs (`nx.compose`), keeps the largest connected road component, and runs Dijkstra shortest-path routing. |

---

## 3. How It Was Implemented (4-Step Pipeline)

1. **Tiled District Backbone (`11` geographic tiles):**
   * Downloading two entire districts in a single query times out public Overpass servers.
   * We split the two districts into **11 overlapping `0.26° × 0.28°` tiles** (skipping the ocean-only southeast tile) and fetched all highways and district connectors (`motorway`, `trunk`, `primary`, `secondary`, `tertiary` + link ramps), yielding **5,328 arterial nodes**.
2. **Dense Urban Street Cores (`10` high-density hubs):**
   * Around major emergency/population centers (KGH/Jagadamba/MVP, NAD/Airport, Gajuwaka, Madhurawada/Rushikonda, Dakamarri/Raghu/Tagarapuvalasa, Bheemili, Pendurthi/Kothavalasa, Vizianagaram Town/GGH, Bhogapuram, Nellimarla), we downloaded **full driveable street detail** (`network_type="drive"`) and composed everything into one connected graph.
   * **Emergency Speed Annotation:** Every road edge was tagged with `emg_speed_kph` (e.g., `68–75 km/h` on NH-16/motorways, `44–54 km/h` on primary/secondary roads, `28–36 km/h` on urban streets, or `1.1×` posted `maxspeed`) and `emg_time_s` (travel seconds).
3. **Real Places & Named Street Extraction:**
   * Extracted all mapped hospitals, fire stations, police stations, colleges, universities, cities, towns, suburbs, villages, railway stations, and airports across both districts, snapping each one to its `nearest_node` in the graph.
   * Extracted every unique named road/highway (`NH-16`, local streets) into a street lookup index for offline voice/text geocoding.
4. **Hub-to-Hub Verification Matrix:**
   * Ran `nx.single_source_dijkstra(..., weight="emg_time_s")` across 17 major hubs to verify real-world road distances and emergency ETAs.

---

## 4. Generated Files & Verified Outputs

| File | Size / Count | What It Gives Our App |
|---|---|---|
| [ap_vizag_vzm_drive.graphml](file:///c:/Users/chait/Desktop/X-Force/backend/data/ap_vizag_vzm_drive.graphml) | `43.86 MB` (`37,511` nodes, `98,247` edges) | Offline, `<5 ms` real street distance, ETA, and map route polylines anywhere across both districts. |
| [ap_places_gazetteer.json](file:///c:/Users/chait/Desktop/X-Force/backend/data/ap_places_gazetteer.json) | `0.50 MB` (`2,353` real places: `373` hospitals, `7` fire stations, `110` colleges/universities, `28` towns/cities, etc.) | Instant fuzzy matching from spoken/typed place names to exact GPS coordinates & graph nodes. |
| [ap_streets_index.json](file:///c:/Users/chait/Desktop/X-Force/backend/data/ap_streets_index.json) | `0.07 MB` (`568` named roads/highways) | Resolves spoken road/highway names offline without external geocoder API delays. |
| [ap_hub_matrix.json](file:///c:/Users/chait/Desktop/X-Force/backend/data/ap_hub_matrix.json) | `0.03 MB` (`17 × 17` hub matrix) | Pre-verified baseline distances (e.g., `KGH → Raghu College: 36.4 km / 33.3 min`, `Vizianagaram GGH → Raghu: 17.89 km / 18.4 min`). |

---

## 5. Why This Matters for Phase 2 & Demo Reliability
* **Zero live map API dependency:** Once built, the app never needs Overpass or Google Maps during judging—routing works **100% offline**.
* **Authentic inter-district constraints:** Real distances (like `67.47 km` from Gajuwaka to Vizianagaram GGH vs. `17.89 km` from Vizianagaram GGH to Dakamarri) naturally showcase why `max_travel_km` limits and inter-district standby coverage matter.
