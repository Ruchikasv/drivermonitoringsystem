"""
Regression tests for:
1. Trips Page Alcohol Status & Safety Lockout Behavior
2. Driver Deletion (Fire Driver) & CORS & Safety Audit Retention
3. Multi-Tenant Identity, Biometric Isolation & Live Surveillance Isolation
"""

import sqlite3
import numpy as np
import pytest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from app.api.main import app
from app.database.connection import get_connection, init_db
from app.database.driver_repository import DriverRepository
from app.database.vehicle_repository import VehicleRepository
from app.database.owner_repository import OwnerRepository, OwnerRecord
from app.database.monitoring_repository import MonitoringRepository
from app.face_recognition.detector import DetectedFace
from app.hardware.alcohol_sensor import (
    mq3_serial_reader,
    STATE_WARMING_UP,
    STATE_CALIBRATING,
    STATE_NORMAL,
    STATE_POTENTIAL_ALCOHOL,
)
from app.api.monitoring_ws import LIVE_SESSION_METRICS, get_all_live_metrics


@pytest.fixture(autouse=True)
def clean_state():
    mq3_serial_reader.reset_state_for_testing()
    LIVE_SESSION_METRICS.clear()
    yield
    mq3_serial_reader.reset_state_for_testing()
    LIVE_SESSION_METRICS.clear()


@pytest.fixture
def env():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    init_db(conn)

    o_repo = OwnerRepository(conn)
    owner1_id = o_repo.create_owner("Owner 1", "owner1@fleet.com", "Password123!")
    owner1 = o_repo.get_owner_by_id(owner1_id)

    owner2_id = o_repo.create_owner("Owner 2", "owner2@fleet.com", "Password123!")
    owner2 = o_repo.get_owner_by_id(owner2_id)

    d_repo = DriverRepository(conn)
    # Base embedding 1 for driver 1 (Owner 1)
    emb1 = np.zeros(512, dtype=np.float32)
    emb1[0] = 1.0
    d1_id = d_repo.add_driver(name="Driver Alpha", embedding=emb1, license_no="DL-O1-001", owner_id=owner1_id)

    # Base embedding 2 for driver 2 (Owner 2)
    emb2 = np.zeros(512, dtype=np.float32)
    emb2[1] = 1.0
    d2_id = d_repo.add_driver(name="Driver Beta", embedding=emb2, license_no="DL-O2-002", owner_id=owner2_id)

    # Duplicate face embedding: Driver Gamma registered under Owner 2 has exact same embedding as Driver Alpha (emb1)
    d_gamma_id = d_repo.add_driver(name="Driver Gamma", embedding=emb1, license_no="DL-O2-003", owner_id=owner2_id)

    v_repo = VehicleRepository(conn)
    v1_id = v_repo.add_vehicle(registration_number="KA-01-AA-1111", model="Truck A", vehicle_type="Heavy", owner_id=owner1_id)
    v_repo.assign_vehicle(driver_id=d1_id, vehicle_id=v1_id, owner_id=owner1_id)

    v2_id = v_repo.add_vehicle(registration_number="KA-02-BB-2222", model="Truck B", vehicle_type="Heavy", owner_id=owner2_id)
    v_repo.assign_vehicle(driver_id=d2_id, vehicle_id=v2_id, owner_id=owner2_id)

    m_repo = MonitoringRepository(conn)
    # Active session for Owner 1
    s1_id = m_repo.create_session(driver_id=d1_id, vehicle_id=v1_id, owner_id=owner1_id)
    # Active session for Owner 2
    s2_id = m_repo.create_session(driver_id=d2_id, vehicle_id=v2_id, owner_id=owner2_id)

    from app.api.dependencies import get_current_owner, get_optional_owner
    from app.api.auth import _get_db
    from app.api.trips import _get_repos as _get_trips_repos
    from app.api.drivers import _get_repos as _get_drivers_repos
    from app.api.monitoring import _get_repo as _get_m_repo

    def _override_trips():
        yield conn, MonitoringRepository(conn), DriverRepository(conn), VehicleRepository(conn)

    def _override_drivers():
        yield conn, DriverRepository(conn), VehicleRepository(conn), MonitoringRepository(conn)

    def _override_monitoring():
        yield MonitoringRepository(conn)

    app.dependency_overrides[get_connection] = lambda: conn
    app.dependency_overrides[_get_db] = lambda: conn
    app.dependency_overrides[_get_trips_repos] = _override_trips
    app.dependency_overrides[_get_drivers_repos] = _override_drivers
    app.dependency_overrides[_get_m_repo] = _override_monitoring

    client = TestClient(app)

    yield {
        "client": client,
        "conn": conn,
        "owner1": owner1,
        "owner2": owner2,
        "d1_id": d1_id,
        "d2_id": d2_id,
        "d_gamma_id": d_gamma_id,
        "s1_id": s1_id,
        "s2_id": s2_id,
        "emb1": emb1,
        "emb2": emb2,
    }

    app.dependency_overrides.clear()
    conn.close()


def test_missing_tenant_context_rejected_safely(env):
    """Unauthenticated driver auth/registration requests are rejected with 401 and never trust frontend owner_id."""
    client = env["client"]
    from app.api.dependencies import get_current_owner, get_optional_owner
    app.dependency_overrides[get_current_owner] = lambda: None
    app.dependency_overrides[get_optional_owner] = lambda: None

    # Dummy image
    import cv2, base64
    dummy_img = np.zeros((50, 50, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", dummy_img)
    b64_str = base64.b64encode(buf).decode("utf-8")

    # 1. Authenticate without owner session (even if spoofed owner_id is sent in body)
    res = client.post("/auth/authenticate", json={"frame_b64": b64_str, "owner_id": env["owner1"].owner_id})
    assert res.status_code == 401

    # 2. Register without owner session (even if spoofed owner_id is sent in body)
    mock_detector = MagicMock()
    mock_detector.detect_single_face.return_value = DetectedFace(
        bbox=np.array([5, 5, 40, 40]), score=0.95, embedding=np.ones(512, dtype=np.float32)
    )
    with patch("app.api.auth._get_detector", return_value=mock_detector):
        res = client.post("/auth/register", json={"name": "No Tenant", "frames_b64": [b64_str], "owner_id": env["owner1"].owner_id})
        assert res.status_code == 401


def test_face_isolation_same_face_different_owners(env):
    """The same physical face registered under two owners never cross-assigns identity and ignores spoofed owner_id."""
    client = env["client"]
    emb1 = env["emb1"]
    from app.api.dependencies import create_access_token

    token_o1 = create_access_token({"sub": str(env["owner1"].owner_id)})
    token_o2 = create_access_token({"sub": str(env["owner2"].owner_id)})

    mock_detector = MagicMock()
    mock_detector.detect_single_face.return_value = DetectedFace(
        bbox=np.array([10, 10, 80, 80]), score=0.99, embedding=emb1
    )

    import cv2, base64
    dummy_img = np.zeros((100, 100, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", dummy_img)
    b64_str = base64.b64encode(buf).decode("utf-8")

    with patch("app.api.auth._get_detector", return_value=mock_detector):
        # Authenticate under Owner 1's verified JWT (even if frontend tries spoofing owner_id=owner2)
        res1 = client.post(
            "/auth/authenticate",
            headers={"Authorization": f"Bearer {token_o1}"},
            json={"frame_b64": b64_str, "owner_id": env["owner2"].owner_id},
        )
        assert res1.status_code == 200
        data1 = res1.json()
        assert data1["driver_id"] == env["d1_id"]
        assert data1["name"] == "Driver Alpha"

        # Authenticate with the SAME face under Owner 2's verified JWT
        res2 = client.post(
            "/auth/authenticate",
            headers={"Authorization": f"Bearer {token_o2}"},
            json={"frame_b64": b64_str, "owner_id": env["owner1"].owner_id},
        )
        assert res2.status_code == 200
        data2 = res2.json()
        assert data2["driver_id"] == env["d_gamma_id"]
        assert data2["name"] == "Driver Gamma"
        assert data2["driver_id"] != env["d1_id"]


def test_face_isolation_single_owner_rejection(env):
    """A face registered only under Owner 1 cannot authenticate under Owner 2."""
    client = env["client"]
    from app.api.dependencies import create_access_token
    token_o2 = create_access_token({"sub": str(env["owner2"].owner_id)})

    # Unique face registered only under Owner 1 (index 10 is 1.0)
    emb_unique = np.zeros(512, dtype=np.float32)
    emb_unique[10] = 1.0
    d_repo = DriverRepository(env["conn"])
    d_repo.add_driver(name="Owner 1 Only Driver", embedding=emb_unique, license_no="DL-O1-999", owner_id=env["owner1"].owner_id)

    mock_detector = MagicMock()
    mock_detector.detect_single_face.return_value = DetectedFace(
        bbox=np.array([10, 10, 80, 80]), score=0.99, embedding=emb_unique
    )

    import cv2, base64
    dummy_img = np.zeros((100, 100, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", dummy_img)
    b64_str = base64.b64encode(buf).decode("utf-8")

    with patch("app.api.auth._get_detector", return_value=mock_detector):
        # Attempt to authenticate under Owner 2's verified JWT (even if spoofing owner1 in body)
        res = client.post(
            "/auth/authenticate",
            headers={"Authorization": f"Bearer {token_o2}"},
            json={"frame_b64": b64_str, "owner_id": env["owner1"].owner_id},
        )
        assert res.status_code == 401
        assert "not recognised" in res.json()["detail"].lower()


def test_surveillance_and_session_isolation(env):
    """Owner 1 cannot view Owner 2's live surveillance or active sessions."""
    client = env["client"]
    from app.api.dependencies import get_current_owner, get_optional_owner

    # Set authenticated owner to Owner 1
    app.dependency_overrides[get_current_owner] = lambda: env["owner1"]
    app.dependency_overrides[get_optional_owner] = lambda: env["owner1"]

    # 1. /sessions/active returns only Owner 1's session
    res = client.get("/sessions/active")
    assert res.status_code == 200
    sessions = res.json()
    session_ids = [s["session_id"] for s in sessions]
    assert env["s1_id"] in session_ids
    assert env["s2_id"] not in session_ids

    # 2. Direct live stream inspection for Owner 2's session by Owner 1 is 403 Forbidden
    res_direct = client.get(f"/sessions/{env['s2_id']}/live")
    assert res_direct.status_code == 403
    assert "Unauthorized" in res_direct.json()["detail"]

    # 3. LIVE_SESSION_METRICS filtering by owner_id
    LIVE_SESSION_METRICS[env["s1_id"]] = {"owner_id": env["owner1"].owner_id, "ear": 0.3}
    LIVE_SESSION_METRICS[env["s2_id"]] = {"owner_id": env["owner2"].owner_id, "ear": 0.35}

    metrics_o1 = get_all_live_metrics(owner_id=env["owner1"].owner_id)
    assert env["s1_id"] in metrics_o1
    assert env["s2_id"] not in metrics_o1


def test_fire_driver_cors_and_evidence_preservation(env):
    """
    Fire driver:
    - Preflight OPTIONS returns CORS headers
    - DELETE returns CORS headers
    - Historical incidents, ratings, and vehicle assignment audit are preserved
    - Physical evidence files are NOT deleted
    """
    client = env["client"]
    conn = env["conn"]
    from app.api.dependencies import get_current_owner, get_optional_owner

    app.dependency_overrides[get_current_owner] = lambda: env["owner1"]
    app.dependency_overrides[get_optional_owner] = lambda: env["owner1"]

    # Insert an incident with screenshot path and a safety rating
    m_repo = MonitoringRepository(conn)
    inc_id = m_repo.create_incident(
        session_id=env["s1_id"],
        driver_id=env["d1_id"],
        vehicle_id=1,
        event_type="warning",
        alert_level=2,
        kss_score=6.0,
        ear=0.22,
        mar=0.30,
        perclos=0.25,
        head_pitch_deg=5.0,
        evidence_path="/evidence/inc_123.jpg",
        owner_id=env["owner1"].owner_id,
    )
    conn.execute(
        "INSERT INTO driver_safety_ratings (driver_id, total_sessions, safety_score, total_incidents, critical_incidents, last_updated, owner_id) VALUES (?, 10, 88.5, 1, 0, '2026-10-21T00:00:00Z', ?)",
        (env["d1_id"], env["owner1"].owner_id),
    )
    conn.commit()

    # 1. Preflight OPTIONS request from frontend origin
    options_res = client.options(
        f"/drivers/{env['d1_id']}",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "DELETE",
        },
    )
    assert options_res.status_code == 200
    assert options_res.headers.get("access-control-allow-origin") == "http://localhost:5173"

    # 2. DELETE request from frontend origin
    delete_res = client.delete(
        f"/drivers/{env['d1_id']}",
        headers={"Origin": "http://localhost:5173"},
    )
    assert delete_res.status_code == 200
    assert delete_res.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert delete_res.json()["status"] == "success"

    # 3. Verify driver is marked inactive but NOT deleted
    driver_row = conn.execute("SELECT * FROM drivers WHERE driver_id = ?", (env["d1_id"],)).fetchone()
    assert driver_row["is_active"] == 0
    assert driver_row["deleted_at"] is not None
    assert driver_row["face_embedding"] is None  # biometric removed for safety

    # 4. Verify historical incident record is intact
    inc_row = conn.execute("SELECT * FROM monitoring_incidents WHERE incident_id = ?", (inc_id,)).fetchone()
    assert inc_row is not None
    assert inc_row["evidence_path"] == "/evidence/inc_123.jpg"

    # 5. Verify safety rating is intact
    rating_row = conn.execute("SELECT * FROM driver_safety_ratings WHERE driver_id = ?", (env["d1_id"],)).fetchone()
    assert rating_row is not None
    assert rating_row["safety_score"] == 88.5

    # 6. Cross-tenant delete protection: Owner 1 cannot delete Owner 2's driver
    unauth_delete = client.delete(
        f"/drivers/{env['d2_id']}",
        headers={"Origin": "http://localhost:5173"},
    )
    assert unauth_delete.status_code == 404


def test_trips_page_alcohol_sensor_state_and_lockout(env):
    """
    Trips page reflects real-time alcohol sensor state:
    - WARMING_UP
    - CALIBRATING
    - NORMAL
    - Active persistent lockout (even when analog reading drops)
    - Authorized owner resolution clears lockout
    """
    client = env["client"]
    from app.api.dependencies import get_current_owner, get_optional_owner

    app.dependency_overrides[get_current_owner] = lambda: env["owner1"]
    app.dependency_overrides[get_optional_owner] = lambda: env["owner1"]

    # 1. When sensor is warming up
    mq3_serial_reader.warmup_duration_s = 60.0
    mq3_serial_reader.process_reading(100, 1)
    res_warm = client.get("/trips/")
    assert res_warm.status_code == 200
    trips = res_warm.json()
    active_trip = next(t for t in trips if t["session_id"] == env["s1_id"])
    assert active_trip["alcohol_state"] == STATE_WARMING_UP
    assert "Sensor Warming Up" in active_trip["alcohol_status"]

    # 2. When sensor is calibrating
    mq3_serial_reader._warmup_start_epoch = 1.0  # expire warmup
    mq3_serial_reader.process_reading(100, 1)
    res_cal = client.get("/trips/")
    active_trip = next(t for t in res_cal.json() if t["session_id"] == env["s1_id"])
    assert active_trip["alcohol_state"] == STATE_CALIBRATING
    assert "Calibrating" in active_trip["alcohol_status"]

    # 3. Finish calibration and trigger persistent alcohol lockout
    mq3_serial_reader._calibration_samples = [70] * 10
    mq3_serial_reader._current_state = STATE_NORMAL
    mq3_serial_reader.process_reading(650, 0)
    mq3_serial_reader.process_reading(650, 0)
    mq3_serial_reader.process_reading(650, 0)
    assert mq3_serial_reader.is_locked() is True

    res_lock = client.get("/trips/")
    active_trip = next(t for t in res_lock.json() if t["session_id"] == env["s1_id"])
    assert active_trip["is_locked_out"] is True
    assert "Lockout Active" in active_trip["alcohol_status"]

    # 4. Critical requirement: Reading drops below threshold, lockout MUST REMAIN ACTIVE
    mq3_serial_reader.process_reading(50, 1)
    assert mq3_serial_reader.is_locked() is True
    res_still_locked = client.get("/trips/")
    active_trip = next(t for t in res_still_locked.json() if t["session_id"] == env["s1_id"])
    assert active_trip["is_locked_out"] is True
    assert "Lockout Active" in active_trip["alcohol_status"]

    # 5. Owner-authorized lockout resolution
    resolve_res = client.post(
        "/api/alcohol/resolve",
        json={"reason": "Verified driver is sober with breathalyzer test"},
    )
    assert resolve_res.status_code == 200
    assert mq3_serial_reader.is_locked() is False

    # Trips page reflects cleared status
    res_cleared = client.get("/trips/")
    active_trip = next(t for t in res_cleared.json() if t["session_id"] == env["s1_id"])
    assert active_trip["is_locked_out"] is False
    assert "Normal" in active_trip["alcohol_status"]
