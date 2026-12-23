from __future__ import annotations

import io
import wave
from fastapi.testclient import TestClient

from app.ai_intake import enrich_and_fuse_reports
from app.ap_geocoder import gazetteer
from app.main import app, state
from app.models import RawCallerReport, UrgencyWeights
from app.routing import router
from app.solver_cpsat import solve_cpsat
from app.urgency import rank_incidents


client = TestClient(app)


def _auth_headers() -> dict[str, str]:
    resp = client.post(
        "/api/auth/login",
        json={"email": "commander@gmail.com", "password": "commander123"},
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _make_dummy_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 8000)  # 0.5s silence
    return buf.getvalue()


def test_ap_osm_graph_and_gazetteer_loaded() -> None:
    assert router.using_osm_graph is True
    assert len(router.node_coords) > 30000
    assert len(gazetteer.places) > 2000

    lat, lon, matched, dist, conf = gazetteer.resolve_location("Crash near Raghu Engineering College Dakamarri")
    assert conf == "HIGH"
    assert dist == "Visakhapatnam"
    assert 17.90 <= lat <= 18.02

    d_km, eta_m, coords = router.route(17.7107, 83.3065, 17.9682, 83.4126)  # KGH -> Raghu
    assert 30.0 <= d_km <= 45.0
    assert eta_m > 20.0
    assert len(coords) >= 3


def test_req01_hybrid_bm25_and_semantic_fusion_across_ap_places() -> None:
    reports = [
        RawCallerReport(
            report_id="R1",
            caller_text="4-car highway pileup on NH-16 near Madhurawada cricket stadium!",
            location_phrase="Madhurawada",
            timestamp_iso="2026-03-14T17:40:00Z",
            people_affected=5,
        ),
        RawCallerReport(
            report_id="R2",
            caller_text="Multiple cars collided at PM Palem Madhurawada on NH16",
            location_phrase="PM Palem",
            timestamp_iso="2026-03-14T17:41:00Z",
            people_affected=6,
        ),
        RawCallerReport(
            report_id="R3",
            caller_text="Someone collapsed with heart attack at Vizianagaram RTC Complex",
            location_phrase="Vizianagaram RTC Complex",
            timestamp_iso="2026-03-14T17:41:10Z",
            people_affected=1,
        ),
    ]
    fused, _, sim_label = enrich_and_fuse_reports(reports)
    assert "BM25" in sim_label
    assert len(fused) == 2
    assert any(inc.report_count == 2 for inc in fused)


def test_req02_and_req08_urgency_weights_and_rank_shifts() -> None:
    hdrs = _auth_headers()
    state.load("vizag_vzm_surge")
    base_res = client.get("/api/state", headers=hdrs).json()
    assert len(base_res["weight_docs"]) == 5

    resp = client.put(
        "/api/weights",
        headers=hdrs,
        json={
            "severity": 0.05,
            "life_safety": 0.05,
            "wait_time": 0.80,
            "escalation": 0.05,
            "corroboration": 0.05,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert abs(sum(data["normalized_weights"].values()) - 1.0) < 0.01
    # Raghu student aid waited 17m -> should rise significantly when wait_time=0.80
    raghu_inc = next(i for i in data["incidents"] if "Raghu" in i["title"])
    assert raghu_inc["rank_delta"] > 0
    assert any(c["change_type"] == "RANK_SHIFT" for c in data["plan"]["diff_from_previous"])


def test_req03_constraints_availability_capacity_and_range() -> None:
    state.load("vizag_vzm_surge")
    for u in state.resources:
        if u.id == "VSP-ALS-04":
            u.max_travel_km = 1.0
        if u.id == "VZM-ALS-01":
            u.status = "UNAVAILABLE"
            u.unavailable_reason = "Mechanical failure"

    ranked = rank_incidents(state.incidents, UrgencyWeights())
    plan = solve_cpsat(ranked, state.resources, router, UrgencyWeights().normalized())
    assert plan.solve_time_ms < 200.0
    assigned = {a.unit_id for a in plan.allocations}
    assert "VZM-ALS-01" not in assigned
    for a in plan.allocations:
        u = next(unit for unit in state.resources if unit.id == a.unit_id)
        assert a.distance_km <= u.max_travel_km
        assert len(a.reasons) >= 2


def test_req04_req06_req07_langgraph_recalc_diff_and_human_gate() -> None:
    hdrs = _auth_headers()
    state.load("dakamarri_coverage_paradox")

    add_resp = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Cardiac Arrest @ MVP Colony Double Road",
            "incident_type": "Cardiac Arrest / 108-ALS Critical",
            "address": "MVP Colony",
            "people_affected": 1,
            "vulnerable_site": True,
            "wait_minutes": 0.0,
            "escalation_risk": 0.95,
            "report_count": 2,
        },
    )
    assert add_resp.status_code == 200
    d1 = add_resp.json()
    assert d1["plan"]["total_pipeline_ms"] < 10000.0
    assert any(c["change_type"] == "ADDED" for c in d1["plan"]["diff_from_previous"])
    assert any(t["status"] == "PAUSED_FOR_HUMAN" for t in d1["plan"]["pipeline_trace"])

    als_alloc = next(a for a in d1["plan"]["allocations"] if a["unit_type"] == "108-ALS")
    dis_resp = client.patch(
        f"/api/resources/{als_alloc['unit_id']}",
        headers=hdrs,
        json={"status": "UNAVAILABLE", "reason": "Tyre blowout on NH-16"},
    )
    assert dis_resp.status_code == 200
    d2 = dis_resp.json()
    assert any(
        c["change_type"] in ("UNIT_CHANGED", "UNMET_ALERT", "RELOCATED")
        for c in d2["plan"]["diff_from_previous"]
    )

    target_alloc = d2["plan"]["allocations"][0]
    assert target_alloc["approval_status"] == "PENDING_HUMAN"
    dec_resp = client.post(
        f"/api/allocations/{target_alloc['allocation_id']}/decision",
        headers=hdrs,
        json={"decision": "APPROVE", "dispatcher_name": "VSP-Commander", "note": "Dispatched on 108 VHF"},
    )
    assert dec_resp.status_code == 200
    d3 = dec_resp.json()
    updated = next(a for a in d3["plan"]["allocations"] if a["allocation_id"] == target_alloc["allocation_id"])
    assert updated["approval_status"] == "APPROVED"
    # Verify unit transitioned to DISPATCHED & active_missions locked, then resolved frees it
    disp_unit = next(u for u in d3["resources"] if u["id"] == target_alloc["unit_id"])
    assert disp_unit["status"] == "DISPATCHED"
    assert any(m["allocation_id"] == target_alloc["allocation_id"] for m in d3["active_missions"])

    res_resp = client.patch(f"/api/incidents/{target_alloc['incident_id']}/resolve", headers=hdrs)
    assert res_resp.status_code == 200
    d4 = res_resp.json()
    freed_unit = next(u for u in d4["resources"] if u["id"] == target_alloc["unit_id"])
    assert freed_unit["status"] == "AVAILABLE"


def test_cross_batch_dedup_and_single_incident_batch_approval() -> None:
    hdrs = _auth_headers()
    state.load("live_standby_empty")
    # Send 2 separate sequential messages about the exact same problem at Raghu Engineering College
    r1 = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Cardiac arrest at Raghu Engineering College gate",
            "incident_type": "Cardiac Arrest / 108-ALS Critical",
            "address": "Raghu Engineering College",
            "people_affected": 1,
            "vulnerable_site": True,
        },
    )
    assert r1.status_code == 200
    assert len(r1.json()["incidents"]) == 1

    r2 = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Person collapsed unconscious at Raghu College Dakamarri",
            "incident_type": "Cardiac Arrest / 108-ALS Critical",
            "address": "Raghu Engineering College",
            "people_affected": 1,
            "vulnerable_site": True,
        },
    )
    assert r2.status_code == 200
    data2 = r2.json()
    # Must merge into the 1 existing incident instead of creating a duplicate!
    assert len(data2["incidents"]) == 1
    assert data2["incidents"][0]["report_count"] == 2
    assert len(data2["plan"]["allocations"]) == 1

    # Now test multi-unit incident batch approval (1 click approves ALL units at once)
    r3 = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Warehouse structure fire at NAD Junction",
            "incident_type": "Structure / Industrial Fire",
            "address": "NAD Junction",
            "people_affected": 10,
            "vulnerable_site": True,
        },
    )
    assert r3.status_code == 200
    fire_inc = next(i for i in r3.json()["incidents"] if "NAD" in i["address"])
    fire_allocs = [a for a in r3.json()["plan"]["allocations"] if a["incident_id"] == fire_inc["id"]]
    assert len(fire_allocs) >= 2

    batch_resp = client.post(
        f"/api/incidents/{fire_inc['id']}/decision",
        headers=hdrs,
        json={"decision": "APPROVE", "dispatcher_name": "Commander-01", "note": "Approve all at once"},
    )
    assert batch_resp.status_code == 200
    bdata = batch_resp.json()
    for fa in fire_allocs:
        u = next(unit for unit in bdata["resources"] if unit["id"] == fa["unit_id"])
        assert u["status"] == "DISPATCHED"


def test_audio_drop_endpoint() -> None:
    hdrs = _auth_headers()
    state.load("vizag_vzm_surge")
    wav_bytes = _make_dummy_wav()
    resp = client.post(
        "/api/intake/audio",
        headers=hdrs,
        files=[("files", ("madhurawada_crash_call1.wav", wav_bytes, "audio/wav"))],
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["plan"]["total_pipeline_ms"] < 10000.0


def test_word_boundary_prevents_acident_matching_acid_hazmat() -> None:
    from app.ai_intake import classify_ap_emergency

    prof = classify_ap_emergency(
        "there is an acident at Raghu Engineering College, an Auto collided with a bike and severe injuries for 2 people"
    )
    assert prof["canonical_type"] == "NH-16 / Road Accident"


def test_database_store_round_trip_persistence(tmp_path) -> None:
    from app.db import DatabaseStore

    db_file = tmp_path / "test_dispatch.db"
    store = DatabaseStore(database_url=f"sqlite:///{db_file}", force_enable=True)
    assert store.is_connected is True
    assert store.load_state() is None

    state.load("vizag_vzm_surge")
    saved_ok = store.save_state(
        scenario_id=state.scenario_id,
        scenario_note=state.scenario_note,
        solver_mode=state.solver_mode,
        plan_version=state.plan_version,
        weights=state.weights,
        current_plan=state.current_plan,
        incidents=state.incidents,
        resources=state.resources,
        active_missions=state.active_missions,
        audit_log=state.audit_log,
    )
    assert saved_ok is True

    reloaded = store.load_state()
    assert reloaded is not None
    assert reloaded["scenario_id"] == "vizag_vzm_surge"
    assert len(reloaded["incidents"]) == len(state.incidents)
    assert len(reloaded["resources"]) == len(state.resources)
    assert reloaded["current_plan"].plan_version == state.current_plan.plan_version
    assert len(reloaded["audit_log"]) == len(state.audit_log)


def test_dispatched_incident_does_not_swallow_new_intake_calls() -> None:
    hdrs = _auth_headers()
    state.load("live_standby_empty")
    r1 = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Multi-vehicle collision on NH-16 near Madhurawada Cricket Stadium",
            "incident_type": "Multi-vehicle collision on NH-16 near Madhurawada Cricket Stadium",
            "address": "Madhurawada (NH-16)",
            "people_affected": 4,
            "vulnerable_site": True,
        },
    )
    assert r1.status_code == 200
    inc1_id = r1.json()["incidents"][0]["id"]
    app_res = client.post(
        f"/api/incidents/{inc1_id}/decision",
        headers=hdrs,
        json={"decision": "APPROVE", "dispatcher_name": "Commander-01", "note": "Dispatch"},
    )
    assert app_res.status_code == 200

    # Subsequent calls at Madhurawada after prior incident is DISPATCHED must create a new OPEN incident
    r2 = client.post(
        "/api/incidents",
        headers=hdrs,
        json={
            "title": "Car overturned near PM Palem Madhurawada on National Highway 16, ambulance needed",
            "incident_type": "Car overturned near PM Palem Madhurawada on National Highway 16",
            "address": "PM Palem",
            "people_affected": 2,
            "vulnerable_site": True,
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    open_incs = [i for i in d2["incidents"] if i["status"] == "OPEN"]
    assert len(open_incs) == 1
    assert len(d2["plan"]["allocations"]) >= 1


def test_zero_form_mobile_sos_and_fire_accident_classification() -> None:
    from app.ai_intake import classify_ap_emergency

    assert classify_ap_emergency("fire accident in godown near NAD")["canonical_type"] == "Structure / Industrial Fire"

    state.load("live_standby_empty")
    resp = client.post(
        "/api/intake/signal",
        json={
            "raw_text": "Two-wheeler skid near Raghu Engineering College Dakamarri, rider hurt",
            "source_channel": "MOBILE_SOS",
            "device_id": "MOB-TEST01",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    # Unauthenticated citizen SOS gets scoped receipt & tracking, never full incidents dump
    assert "incidents" not in data
    inc_id = data["intake_receipt"]["incident_id"]
    assert inc_id is not None
    assert data["tracking"]["stage"] in ("AWAITING_COMMANDER", "DISPATCHED", "QUEUED")

    track_resp = client.get(f"/api/sos/track/{inc_id}")
    assert track_resp.status_code == 200
    assert track_resp.json()["vulnerable_reason"] is not None

    hdrs = _auth_headers()
    admin_state = client.get("/api/state", headers=hdrs).json()
    inc = next(i for i in admin_state["incidents"] if i["id"] == inc_id)
    assert inc["vulnerable_site"] is True
    assert inc["vulnerable_reason"] is not None

    wav_bytes = _make_dummy_wav()
    audio_resp = client.post(
        "/api/intake/audio",
        data={"source_channel": "MOBILE_SOS", "device_id": "MOB-TEST01"},
        files=[("files", ("mobile_sos_madhurawada.wav", wav_bytes, "audio/wav"))],
    )
    assert audio_resp.status_code == 200
    assert audio_resp.json()["intake_receipt"]["report_id"] is not None


def test_commander_auth_layer_blocks_unauthenticated_dashboard() -> None:
    assert client.get("/api/state").status_code == 401
    assert client.get("/api/scenarios").status_code == 401
    assert client.post("/api/incidents", json={"title": "Test", "incident_type": "Other", "address": "KGH"}).status_code == 401

    bad = client.post("/api/auth/login", json={"email": "commander@gmail.com", "password": "wrong"})
    assert bad.status_code == 401

    ok = client.post("/api/auth/login", json={"email": "commander@gmail.com", "password": "commander123"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["user"]["email"] == "commander@gmail.com"
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}).status_code == 200


def test_database_security_code_seeded_and_required_for_account_creation(tmp_path) -> None:
    from app.db import DatabaseStore

    db_file = tmp_path / "test_auth.db"
    auth_db = DatabaseStore(database_url=f"sqlite:///{db_file}", force_enable=True)
    assert auth_db.is_connected is True

    codes = auth_db.list_security_codes()
    assert [c["code"] for c in codes] == ["AP108-EOC-903", "AP108-VSP-901", "AP108-VZM-902"]
    assert auth_db.verify_commander_login("commander@gmail.com", "commander123") is not None

    # Wrong security code must be rejected with 403
    bad_user, bad_err, bad_status = auth_db.register_commander(
        name="Unauthorized Caller",
        email="fake@gmail.com",
        password="password123",
        security_code="WRONG-CODE-999",
    )
    assert bad_user is None
    assert bad_status == 403
    assert "security code" in (bad_err or "").lower()

    # Valid pre-seeded security code creates user in database & increments used_count
    created, err, status_code = auth_db.register_commander(
        name="Dr. Ravi Kumar",
        email="ravi.vsp@ap108.gov.in",
        password="secret999",
        security_code="ap108-vsp-901",
    )
    assert status_code == 200 and err is None and created is not None
    assert created["email"] == "ravi.vsp@ap108.gov.in"
    assert auth_db.verify_commander_login("ravi.vsp@ap108.gov.in", "wrongpass") is None
    assert auth_db.verify_commander_login("ravi.vsp@ap108.gov.in", "secret999") is not None

    # Duplicate email must fail with 409
    dup_user, _, dup_status = auth_db.register_commander(
        name="Duplicate",
        email="ravi.vsp@ap108.gov.in",
        password="secret999",
        security_code="AP108-VZM-902",
    )
    assert dup_user is None and dup_status == 409

    # Reload from SQLite file to verify durable DB persistence of user & used_count
    reloaded_db = DatabaseStore(database_url=f"sqlite:///{db_file}", force_enable=True)
    assert reloaded_db.verify_commander_login("ravi.vsp@ap108.gov.in", "secret999") is not None
    vsp_row = next(c for c in reloaded_db.list_security_codes() if c["code"] == "AP108-VSP-901")
    assert vsp_row["used_count"] == 1
    assert vsp_row["last_used_by"] == "ravi.vsp@ap108.gov.in"

    # End-to-end API registration check
    api_bad = client.post(
        "/api/auth/register",
        json={
            "name": "Fake Officer",
            "email": "fake2@gmail.com",
            "password": "password123",
            "security_code": "INVALID-000",
        },
    )
    assert api_bad.status_code == 403

    api_ok = client.post(
        "/api/auth/register",
        json={
            "name": "Vizianagaram Officer",
            "email": "vzm.nodal@ap108.gov.in",
            "password": "vzmPass123",
            "security_code": "AP108-VZM-902",
        },
    )
    assert api_ok.status_code == 200
    tok = api_ok.json()["access_token"]
    assert client.get("/api/state", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    # New account can also sign back in via /api/auth/login
    relogin = client.post(
        "/api/auth/login",
        json={"email": "vzm.nodal@ap108.gov.in", "password": "vzmPass123"},
    )
    assert relogin.status_code == 200
