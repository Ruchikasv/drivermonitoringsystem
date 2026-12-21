"""
End-to-end multi-tenant owner data isolation verification suite.

Covers all required owner-isolation scenarios:
1. Create Owner A and enroll Face X -> Success
2. Create Owner B and enroll Face X -> Success
3. Enroll Face X again under Owner A -> Duplicate face detected (409)
4. Log in as Owner B -> Only Owner B's drivers, vehicles, sessions, incidents, alerts, and metrics are visible
5. Delete Face X under Owner A -> Owner B's enrolled face remains active and authenticates cleanly
6. Switch between owners -> Zero shared/stale data or cookie cross-contamination
7. Create Owner C -> Completely fresh dashboard with zero drivers and zero incidents
8. Attempt to access another owner's driver/vehicle/session/incident/evidence via API or spoof owner_id -> Access denied
9. Owner-scoped vehicle registration and safe SQLite schema migration preserving existing records
"""

import base64
import sqlite3
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from app.database.connection import get_connection, init_db
from app.database.monitoring_repository import MonitoringRepository
from app.face_recognition.detector import DetectedFace


def _make_b64_frame() -> str:
    img = np.zeros((100, 100, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", img)
    return base64.b64encode(buf).decode("utf-8")


@pytest.fixture
def isolated_env():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    init_db(conn)

    from app.api.auth import _get_db
    app.dependency_overrides[get_connection] = lambda: conn
    app.dependency_overrides[_get_db] = lambda: conn

    yield conn

    app.dependency_overrides.clear()
    conn.close()


def test_complete_owner_isolation_workflow(isolated_env):
    conn = isolated_env
    b64_frame = _make_b64_frame()

    # Face X embedding (shared physical driver enrolled independently by Owner A & Owner B)
    face_x_emb = np.zeros(512, dtype=np.float32)
    face_x_emb[0] = 1.0

    # Face Y embedding (unique to Owner B)
    face_y_emb = np.zeros(512, dtype=np.float32)
    face_y_emb[1] = 1.0

    mock_detector = MagicMock()
    mock_detector.detect_single_face.return_value = DetectedFace(
        bbox=np.array([10, 10, 90, 90]),
        score=0.99,
        embedding=face_x_emb,
    )

    client_a = TestClient(app)
    client_b = TestClient(app)
    client_c = TestClient(app)
    anon_client = TestClient(app)

    # 1. Create Owner A and enroll Face X -> Success
    reg_a = client_a.post(
        "/owner/auth/register",
        json={"name": "Owner A", "email": "ownera_e2e@fleet.com", "password": "Password123!"},
    )
    assert reg_a.status_code == 201
    owner_a_id = reg_a.json()["owner_id"]
    headers_a = {"Authorization": f"Bearer {reg_a.json()['token']}"}

    # 2. Create Owner B and enroll Face X -> Success
    reg_b = client_b.post(
        "/owner/auth/register",
        json={"name": "Owner B", "email": "ownerb_e2e@fleet.com", "password": "Password123!"},
    )
    assert reg_b.status_code == 201
    owner_b_id = reg_b.json()["owner_id"]
    headers_b = {"Authorization": f"Bearer {reg_b.json()['token']}"}

    with patch("app.api.auth._get_detector", return_value=mock_detector):
        # Enroll Face X under Owner A (even if a spoofed owner_id is sent, backend uses verified Owner A)
        enroll_a = client_a.post(
            "/auth/register",
            headers=headers_a,
            json={
                "name": "Shared Driver",
                "license_no": "DL-SHARED-001",
                "owner_id": owner_b_id,  # spoof attempt must be ignored
                "frames_b64": [b64_frame, b64_frame],
            },
        )
        assert enroll_a.status_code == 201
        driver_a_id = enroll_a.json()["driver_id"]

        # Verify driver was created under Owner A, NOT Owner B
        assert len(client_a.get("/drivers", headers=headers_a).json()) == 1
        assert len(client_b.get("/drivers", headers=headers_b).json()) == 0

        # Enroll SAME Face X + SAME license under Owner B -> Success!
        enroll_b = client_b.post(
            "/auth/register",
            headers=headers_b,
            json={
                "name": "Shared Driver",
                "license_no": "DL-SHARED-001",
                "frames_b64": [b64_frame, b64_frame],
            },
        )
        assert enroll_b.status_code == 201
        driver_b_id = enroll_b.json()["driver_id"]
        assert driver_b_id != driver_a_id

        # 3. Enroll Face X again under Owner A -> Duplicate face detected (409)
        dup_a = client_a.post(
            "/auth/register",
            headers=headers_a,
            json={
                "name": "Duplicate In A",
                "license_no": "DL-A-DIFF-999",
                "frames_b64": [b64_frame, b64_frame],
            },
        )
        assert dup_a.status_code == 409
        assert "matching facial biometrics" in dup_a.json()["detail"]

        # Also enroll a unique Face Y under Owner B
        mock_detector.detect_single_face.return_value = DetectedFace(
            bbox=np.array([10, 10, 90, 90]),
            score=0.99,
            embedding=face_y_emb,
        )
        enroll_b2 = client_b.post(
            "/auth/register",
            headers=headers_b,
            json={
                "name": "Owner B Only",
                "license_no": "DL-B-ONLY-02",
                "frames_b64": [b64_frame],
            },
        )
        assert enroll_b2.status_code == 201
        driver_b2_id = enroll_b2.json()["driver_id"]

    # Both Owner A and Owner B can register vehicles with identical registration numbers
    veh_a = client_a.post(
        "/vehicles",
        headers=headers_a,
        json={"registration_number": "KA-01-SHARED", "model": "Tata Prima", "vehicle_type": "Truck"},
    )
    assert veh_a.status_code == 200
    veh_a_id = veh_a.json()["vehicle_id"]

    veh_b = client_b.post(
        "/vehicles",
        headers=headers_b,
        json={"registration_number": "KA-01-SHARED", "model": "Volvo FH16", "vehicle_type": "Truck"},
    )
    assert veh_b.status_code == 200
    veh_b_id = veh_b.json()["vehicle_id"]
    assert veh_b_id != veh_a_id

    # Create session and incident for Owner A
    sess_a = client_a.post("/sessions/", headers=headers_a, json={"driver_id": driver_a_id, "vehicle_id": veh_a_id})
    assert sess_a.status_code == 201
    sess_a_id = sess_a.json()["session_id"]

    m_repo = MonitoringRepository(conn)
    inc_a_id = m_repo.create_incident(
        session_id=sess_a_id,
        driver_id=driver_a_id,
        vehicle_id=veh_a_id,
        owner_id=owner_a_id,
        event_type="critical",
        alert_level=3,
        kss_score=8.5,
        ear=0.12,
    )

    # 4. Log in as Owner B -> Only Owner B's drivers, vehicles, and records are visible
    login_b = client_b.post(
        "/owner/auth/login",
        json={"email": "ownerb_e2e@fleet.com", "password": "Password123!"},
    )
    assert login_b.status_code == 200
    b_drivers = client_b.get("/drivers").json()
    assert {d["driver_id"] for d in b_drivers} == {driver_b_id, driver_b2_id}
    assert client_b.get("/incidents/").json() == []
    assert client_b.get("/alerts").json() == []
    assert client_b.get("/trips").json() == []
    b_metrics = client_b.get("/analytics/metrics").json()
    assert b_metrics["total_drivers"] == 2
    assert b_metrics["total_incidents"] == 0

    # 5. Delete Face X under Owner A -> Owner B's enrolled Face X remains unaffected
    del_a = client_a.delete(f"/drivers/{driver_a_id}", headers=headers_a)
    assert del_a.status_code == 200
    assert len(client_a.get("/drivers", headers=headers_a).json()) == 0

    mock_detector.detect_single_face.return_value = DetectedFace(
        bbox=np.array([10, 10, 90, 90]),
        score=0.99,
        embedding=face_x_emb,
    )
    with patch("app.api.auth._get_detector", return_value=mock_detector):
        # Owner A can no longer authenticate deleted Face X
        auth_a_after = client_a.post("/auth/authenticate", headers=headers_a, json={"frame_b64": b64_frame})
        assert auth_a_after.status_code == 404

        # Owner B's Face X still authenticates cleanly!
        auth_b = client_b.post("/auth/authenticate", headers=headers_b, json={"frame_b64": b64_frame})
        assert auth_b.status_code == 200
        assert auth_b.json()["driver_id"] == driver_b_id

    # 6. Switch between owners in a shared browser client -> no shared or stale data
    shared_browser = TestClient(app)
    shared_browser.post("/owner/auth/login", json={"email": "ownera_e2e@fleet.com", "password": "Password123!"})
    assert len(shared_browser.get("/drivers").json()) == 0
    assert len(shared_browser.get("/incidents/").json()) == 1

    shared_browser.post("/owner/auth/login", json={"email": "ownerb_e2e@fleet.com", "password": "Password123!"})
    assert {d["driver_id"] for d in shared_browser.get("/drivers").json()} == {driver_b_id, driver_b2_id}
    assert len(shared_browser.get("/incidents/").json()) == 0

    # 7. Create Owner C -> Completely fresh dashboard with zero drivers and zero metrics
    reg_c = client_c.post(
        "/owner/auth/register",
        json={"name": "Owner C", "email": "ownerc_e2e@fleet.com", "password": "Password123!"},
    )
    assert reg_c.status_code == 201
    headers_c = {"Authorization": f"Bearer {reg_c.json()['token']}"}
    assert client_c.get("/drivers", headers=headers_c).json() == []
    assert client_c.get("/vehicles", headers=headers_c).json() == []
    assert client_c.get("/trips", headers=headers_c).json() == []
    assert client_c.get("/alerts", headers=headers_c).json() == []
    assert client_c.get("/incidents/", headers=headers_c).json() == []
    c_metrics = client_c.get("/analytics/metrics", headers=headers_c).json()
    assert c_metrics["total_drivers"] == 0
    assert c_metrics["total_incidents"] == 0
    assert c_metrics["active_trips"] == 0
    assert c_metrics["fleetSafetyScore"] is None

    # 8. Attempt cross-owner & unauthenticated direct API access -> Access denied
    assert anon_client.get(f"/drivers/{driver_b_id}").status_code == 401
    assert anon_client.get(f"/sessions/{sess_a_id}").status_code == 401
    assert anon_client.post("/auth/register", json={"name": "Hack", "owner_id": owner_b_id, "frames_b64": [b64_frame]}).status_code == 401
    assert anon_client.post("/auth/authenticate", json={"owner_id": owner_b_id, "frame_b64": b64_frame}).status_code == 401

    assert client_c.get(f"/drivers/{driver_b_id}", headers=headers_c).status_code == 404
    assert client_c.put(f"/drivers/{driver_b_id}/profile", headers=headers_c, json={"name": "Tampered"}).status_code == 404
    assert client_c.delete(f"/drivers/{driver_b_id}", headers=headers_c).status_code == 404
    assert client_c.get(f"/vehicles/{veh_a_id}", headers=headers_c).status_code == 404
    assert client_c.get(f"/sessions/{sess_a_id}", headers=headers_c).status_code == 404
    assert client_c.post(f"/sessions/{sess_a_id}/pause", headers=headers_c).status_code == 404
    assert client_c.post("/sessions/", headers=headers_c, json={"driver_id": driver_b_id, "vehicle_id": veh_b_id}).status_code == 404
    assert client_c.get(f"/incidents/{inc_a_id}", headers=headers_c).status_code == 404
    assert client_c.get(f"/incidents/{inc_a_id}/evidence", headers=headers_c).status_code == 404
    assert client_c.get("/evidence/nonexistent.jpg", headers=headers_c).status_code == 404


def test_legacy_sqlite_vehicles_migration_preserves_data_and_allows_cross_owner_plates(tmp_path):
    """Verify init_db safely drops global UNIQUE on vehicles.registration_number while preserving existing data."""
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row

    # Create legacy schema with global UNIQUE on registration_number
    conn.execute("CREATE TABLE owners (owner_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1)")
    conn.execute("CREATE TABLE drivers (driver_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, face_embedding BLOB NOT NULL, created_at TEXT NOT NULL, owner_id INTEGER)")
    conn.execute("CREATE TABLE vehicles (vehicle_id INTEGER PRIMARY KEY AUTOINCREMENT, registration_number TEXT NOT NULL UNIQUE, model TEXT NOT NULL, vehicle_type TEXT NOT NULL, created_at TEXT NOT NULL, owner_id INTEGER)")
    conn.execute("INSERT INTO owners (name, email, password_hash, created_at) VALUES ('O1', 'o1@test.com', 'h', '2026-01-01'), ('O2', 'o2@test.com', 'h', '2026-01-01')")
    conn.execute("INSERT INTO vehicles (registration_number, model, vehicle_type, created_at, owner_id) VALUES ('KA-01-9999', 'Tata', 'Truck', '2026-01-01', 1)")
    conn.commit()

    # Run idempotent init_db migration
    init_db(conn)

    # Verify existing vehicle row is preserved intact
    rows = conn.execute("SELECT * FROM vehicles").fetchall()
    assert len(rows) == 1
    assert rows[0]["registration_number"] == "KA-01-9999"
    assert rows[0]["owner_id"] == 1

    # Verify Owner 2 can now register the exact same registration_number
    from app.database.vehicle_repository import VehicleRepository
    v_repo = VehicleRepository(conn)
    v2_id = v_repo.add_vehicle("KA-01-9999", "Volvo", "Truck", owner_id=2)
    assert v2_id > 1
    conn.close()
