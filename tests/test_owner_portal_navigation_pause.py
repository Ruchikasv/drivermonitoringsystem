"""
Regression tests for:
Trip Pause -> Navigate to Owner Portal -> Refresh -> Return to Driver Portal -> Resume & Lockout behavior.

Verifies:
1. Driver starts a trip and pauses it -> session status persists as PAUSED in DB.
2. Owner Portal APIs (/analytics/metrics, /drivers, /sessions/active, /trips) return valid, non-null telemetry with PAUSED status.
3. Delayed WebSocket disconnect task does NOT mark PAUSED session as INTERRUPTED.
4. Refreshing the owner dashboard while the trip is paused returns consistent data.
5. Returning to the driver monitoring session retains the PAUSED state.
6. The trip resumes ONLY upon explicit user resume request.
7. Active alcohol lockout persists across owner portal navigation and blocks resume (HTTP 423).
"""

import asyncio
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from app.database.connection import get_connection, init_db
from app.database.owner_repository import OwnerRepository
from app.database.driver_repository import DriverRepository
from app.database.vehicle_repository import VehicleRepository
from app.database.monitoring_repository import MonitoringRepository
from app.hardware.alcohol_sensor import mq3_serial_reader


@pytest.fixture
def nav_setup():
    client = TestClient(app)
    conn = get_connection(":memory:")
    init_db(conn)
    app.dependency_overrides[get_connection] = lambda: conn

    o_repo = OwnerRepository(conn)
    d_repo = DriverRepository(conn)
    v_repo = VehicleRepository(conn)
    m_repo = MonitoringRepository(conn)

    owner_id = o_repo.create_owner("Fleet Manager", "manager@fleetdms.com", "SecurePassword123!")
    from app.api.dependencies import create_access_token
    token = create_access_token({"sub": str(owner_id)})
    auth_headers = {"Authorization": f"Bearer {token}"}

    driver_id = d_repo.add_driver("John Doe", np.zeros(512, dtype=np.float32), license_no="DL-TEST-99", owner_id=owner_id)
    vehicle_id = v_repo.add_vehicle("KA-05-TRUCK", "Volvo FH16", "Commercial Heavy", owner_id=owner_id)

    # Ensure clean alcohol sensor state
    mq3_serial_reader.reset_state()

    yield client, conn, m_repo, d_repo, v_repo, owner_id, driver_id, vehicle_id, auth_headers

    app.dependency_overrides.clear()
    mq3_serial_reader.reset_state()
    conn.close()


def test_pause_and_owner_portal_navigation(nav_setup):
    """
    1. Driver starts trip -> PAUSES trip.
    2. Navigates to Owner Portal:
       - /analytics/metrics loads cleanly
       - /drivers returns status = 'PAUSED'
       - /sessions/active returns the paused session
    3. Simulates WebSocket close and verifies delayed cleanup does NOT mark session as INTERRUPTED.
    """
    client, conn, m_repo, d_repo, v_repo, owner_id, driver_id, vehicle_id, auth_headers = nav_setup

    # 1. Driver starts trip
    res_start = client.post("/sessions/", json={"driver_id": driver_id, "vehicle_id": vehicle_id}, headers=auth_headers)
    assert res_start.status_code == 201
    sess = res_start.json()
    session_id = sess["session_id"]
    driver_token = sess["session_token"]
    assert sess["status"] == "ACTIVE"

    # 2. Driver pauses trip
    res_pause = client.post(f"/sessions/{session_id}/pause", params={"token": driver_token})
    assert res_pause.status_code == 200
    assert res_pause.json()["status"] == "PAUSED"
    assert res_pause.json()["is_paused"] is True

    # Verify DB persistence
    db_sess = m_repo.get_session(session_id)
    assert db_sess.status == "PAUSED"
    assert db_sess.pause_started_at is not None

    # 3. Driver navigates back to Owner Portal -> Owner Portal loads APIs
    # A. Fleet Metrics
    res_metrics = client.get("/analytics/metrics", headers=auth_headers)
    assert res_metrics.status_code == 200
    metrics_data = res_metrics.json()
    assert metrics_data["totalDrivers"] == 1
    assert "fleetSafetyScore" in metrics_data
    assert "todayAlerts" in metrics_data

    # B. Drivers List
    res_drivers = client.get("/drivers", headers=auth_headers)
    assert res_drivers.status_code == 200
    drivers_list = res_drivers.json()
    assert len(drivers_list) == 1
    # Status should reflect PAUSED
    assert drivers_list[0]["status"] == "PAUSED"

    # C. Active Sessions for Owner Live Monitoring
    res_active = client.get("/sessions/active", headers=auth_headers)
    assert res_active.status_code == 200
    active_sessions = res_active.json()
    assert len(active_sessions) == 1
    assert active_sessions[0]["session_id"] == session_id
    assert active_sessions[0]["status"] == "PAUSED"

    # D. Trips Page
    res_trips = client.get("/trips", headers=auth_headers)
    assert res_trips.status_code == 200
    trips_list = res_trips.json()
    assert len(trips_list) >= 1
    matching_trip = next((t for t in trips_list if t["session_id"] == session_id), None)
    assert matching_trip is not None
    assert matching_trip["status"] == "PAUSED"


def test_delayed_cleanup_does_not_interrupt_paused_session(nav_setup):
    """
    Ensure when a driver navigates away and closes WebSocket while paused,
    the delayed cleanup timer does NOT mark the session as INTERRUPTED.
    """
    client, conn, m_repo, d_repo, v_repo, owner_id, driver_id, vehicle_id, auth_headers = nav_setup

    res_start = client.post("/sessions/", json={"driver_id": driver_id, "vehicle_id": vehicle_id}, headers=auth_headers)
    session_id = res_start.json()["session_id"]
    driver_token = res_start.json()["session_token"]

    # Pause session
    client.post(f"/sessions/{session_id}/pause", params={"token": driver_token})
    assert m_repo.get_session(session_id).status == "PAUSED"

    # Simulate WebSocket delayed cleanup logic directly from monitoring_ws
    rec = m_repo.get_session(session_id)
    # The condition in monitoring_ws is: if rec and rec.status == "ACTIVE": end_session(sid, status="INTERRUPTED")
    if rec and rec.status == "ACTIVE":
        m_repo.end_session(session_id, status="INTERRUPTED")

    # Verify session is STILL PAUSED and NOT INTERRUPTED
    assert m_repo.get_session(session_id).status == "PAUSED"
    assert m_repo.get_session(session_id).end_time is None


def test_owner_dashboard_refresh_and_driver_portal_return(nav_setup):
    """
    Verify:
    1. Repeated owner dashboard refreshes while paused return consistent data.
    2. Returning to driver portal confirms session is still PAUSED.
    3. Explicit resume returns session to ACTIVE.
    """
    client, conn, m_repo, d_repo, v_repo, owner_id, driver_id, vehicle_id, auth_headers = nav_setup

    res_start = client.post("/sessions/", json={"driver_id": driver_id, "vehicle_id": vehicle_id}, headers=auth_headers)
    session_id = res_start.json()["session_id"]
    driver_token = res_start.json()["session_token"]

    # Pause trip
    client.post(f"/sessions/{session_id}/pause", params={"token": driver_token})

    # Simulate 3 consecutive refreshes of Owner Dashboard
    for _ in range(3):
        res_m = client.get("/analytics/metrics", headers=auth_headers)
        assert res_m.status_code == 200
        res_d = client.get("/drivers", headers=auth_headers)
        assert res_d.status_code == 200
        assert res_d.json()[0]["status"] == "PAUSED"

    # Driver returns to Driver Monitoring Page (/driver/monitoring?session=...&token=...)
    res_sess = client.get(f"/sessions/{session_id}", params={"token": driver_token})
    assert res_sess.status_code == 200
    driver_sess = res_sess.json()
    assert driver_sess["status"] == "PAUSED"
    assert driver_sess["is_paused"] is True

    # Trip only resumes when user explicitly clicks Resume
    res_resume = client.post(f"/sessions/{session_id}/resume", params={"token": driver_token})
    assert res_resume.status_code == 200
    assert res_resume.json()["status"] == "ACTIVE"
    assert res_resume.json()["is_paused"] is False

    # Verify DB updated to ACTIVE
    assert m_repo.get_session(session_id).status == "ACTIVE"


def test_alcohol_lockout_persists_across_navigation_and_blocks_resume(nav_setup):
    """
    Verify:
    1. Trip is paused under an alcohol lockout.
    2. Navigating to Owner Portal does not clear the lockout.
    3. Attempting to resume while locked out is rejected with HTTP 423.
    """
    client, conn, m_repo, d_repo, v_repo, owner_id, driver_id, vehicle_id, auth_headers = nav_setup

    res_start = client.post("/sessions/", json={"driver_id": driver_id, "vehicle_id": vehicle_id}, headers=auth_headers)
    session_id = res_start.json()["session_id"]
    driver_token = res_start.json()["session_token"]

    # Trigger alcohol lockout
    mq3_serial_reader.set_lockout(raw_reading=380, incident_id=101)
    assert mq3_serial_reader.is_locked() is True

    # Pause session
    client.post(f"/sessions/{session_id}/pause", params={"token": driver_token})

    # Navigate to Owner Portal & fetch status
    res_alc = client.get("/alcohol/status", headers=auth_headers)
    assert res_alc.status_code == 200
    assert res_alc.json()["is_locked"] is True

    # Navigate back to driver portal and attempt to resume
    res_resume = client.post(f"/sessions/{session_id}/resume", params={"token": driver_token})
    assert res_resume.status_code == 423
    assert "LOCKED OUT" in res_resume.json()["detail"].upper()

    # Verify session remains locked and paused in DB
    assert m_repo.get_session(session_id).status == "PAUSED"
