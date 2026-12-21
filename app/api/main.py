"""
FastAPI application entry point for the Fleet Safety Management System.

Phase 1  — Driver information, profile, vehicle assignment
Phase 2  — Drowsiness detection engine (NeuraDrive / FYP integration)
Phase 3+ — Monitoring sessions, incidents, evidence, WebSocket streaming
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.drivers import router as drivers_router
from app.api.vehicles import router as vehicles_router
from app.api import auth as auth_module
from app.api.auth import router as auth_router
from app.api.owner_auth import router as owner_auth_router
from app.api.monitoring import router as monitoring_router
from app.api.incidents import router as incidents_router
from app.api.monitoring_ws import router as ws_router
from app.api.simulation_ws import router as simulation_ws_router
from app.api.trips import router as trips_router
from app.api.alerts import router as alerts_router
from app.api.analytics_api import router as analytics_router
from app.api.alcohol import router as alcohol_router
from app.hardware.alcohol_sensor import mq3_serial_reader
from app.config import settings, validate_security_config
from app.database.connection import get_connection, init_db, seed_default_data


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialise security config, database, preload models, and start MQ-3 sensor service."""
    # 1. Enforce security rules & environment checks
    validate_security_config()

    # 2. Database initialisation & migration
    conn = get_connection()
    init_db(conn)
    seed_default_data(conn)
    conn.close()

    # 3. Preload face recognition model before serving requests (skip in cloud role)
    if settings.DMS_ROLE != "cloud":
        auth_module.warmup_detector()

    # 4. Start background MQ-3 sensor reader (skip in cloud role)
    if settings.DMS_ROLE != "cloud":
        try:
            mq3_serial_reader.start()
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning("Could not auto-start MQ-3 serial reader: %s", e)

    yield

    # Shutdown background MQ-3 reader (skip in cloud role)
    if settings.DMS_ROLE != "cloud":
        try:
            mq3_serial_reader.stop()
        except Exception:
            pass


app = FastAPI(
    title="Fleet Safety Management API",
    description=(
        "Backend API for the Intelligent Driver Monitoring and Fleet Safety "
        "Management System for Commercial Vehicles."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# CORS — allow Vite dev server, frontend origin, and credentials for cookies
# ---------------------------------------------------------------------------
cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
if settings.CORS_ORIGINS:
    for o in settings.CORS_ORIGINS.split(","):
        clean_o = o.strip()
        if clean_o and clean_o not in cors_origins:
            cors_origins.append(clean_o)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from fastapi import Request
from fastapi.responses import JSONResponse
import logging

app_logger = logging.getLogger(__name__)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    app_logger.exception("Unhandled server exception on %s %s: %s", request.method, request.url.path, exc)
    origin = request.headers.get("origin")
    response = JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )
    if origin and (origin in cors_origins or "*" in cors_origins):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS, PATCH"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Requested-With, Accept"
    return response

# ---------------------------------------------------------------------------
# Authentication & Resource Routers
# ---------------------------------------------------------------------------
app.include_router(owner_auth_router)
app.include_router(drivers_router)
app.include_router(vehicles_router)
app.include_router(auth_router)

# ---------------------------------------------------------------------------
# Phase 2+ routers (sessions, incidents, ws, trips, alerts, analytics)
# ---------------------------------------------------------------------------
app.include_router(monitoring_router)
app.include_router(incidents_router)
app.include_router(ws_router)
app.include_router(simulation_ws_router)
app.include_router(trips_router)
app.include_router(alerts_router)
app.include_router(analytics_router)
app.include_router(alcohol_router)


import os
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.api.dependencies import get_current_owner
from app.config import settings
from app.database.owner_repository import OwnerRecord

# ---------------------------------------------------------------------------
# Owner-Scoped Evidence Access (replaces public StaticFiles mount)
# ---------------------------------------------------------------------------
evidence_dir = os.path.join(str(settings.PROJECT_ROOT), "app", "evidence")
os.makedirs(evidence_dir, exist_ok=True)


@app.get("/evidence/{file_path:path}")
def get_scoped_evidence_file(
    file_path: str,
    conn=Depends(get_connection),
    current_owner: OwnerRecord = Depends(get_current_owner),
):
    """Serve an evidence file only if it belongs to an incident owned by current_owner."""
    clean_name = os.path.basename(file_path)
    if not clean_name:
        raise HTTPException(status_code=404, detail="Evidence file not found")

    row = conn.execute(
        """
        SELECT evidence_path
        FROM monitoring_incidents
        WHERE owner_id = ?
          AND evidence_path IS NOT NULL
          AND (evidence_path = ? OR evidence_path LIKE ?)
        LIMIT 1
        """,
        (current_owner.owner_id, f"data/evidence/{clean_name}", f"%/{clean_name}"),
    ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Evidence file not found")

    candidates = [
        os.path.join(str(settings.PROJECT_ROOT), row["evidence_path"]),
        os.path.join(str(settings.EVIDENCE_DIR), clean_name),
        os.path.join(evidence_dir, clean_name),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return FileResponse(candidate, media_type="image/jpeg")

    raise HTTPException(status_code=404, detail="Evidence file not found on disk")

# ---------------------------------------------------------------------------
# Static Demo Videos Mount
# ---------------------------------------------------------------------------
demo_videos_dir = os.path.join(str(settings.PROJECT_ROOT), "data", "demo_videos")
os.makedirs(demo_videos_dir, exist_ok=True)
app.mount("/demo-videos", StaticFiles(directory=demo_videos_dir), name="demo_videos")


@app.get("/")
def root():
    """Health check endpoint."""
    return {
        "status": "online",
        "service": "Fleet Safety Management API",
        "version": "2.0.0",
    }


@app.get("/health")
def health():
    """API health check."""
    return {"status": "healthy"}


@app.get("/system/health")
def system_health():
    """Detailed health check of backend subsystems."""
    conn = get_connection()
    db_ok = True
    try:
        conn.execute("SELECT 1").fetchone()
    except Exception:
        db_ok = False
    finally:
        conn.close()

    is_cloud = (settings.DMS_ROLE == "cloud")
    if is_cloud:
        # In cloud role, heavy edge AI and local hardware sensors are intentionally disabled
        all_ok = db_ok
        face_status = "disabled_in_cloud_role"
        drowsiness_status = "disabled_in_cloud_role"
        ws_status = "disabled_in_cloud_role"
        camera_status = "remote_telemetry_gateway"
        mode_str = "cloud_gateway"
    else:
        model_ready, model_err = auth_module.is_model_ready()
        all_ok = db_ok and model_ready
        face_status = "ready" if model_ready else ("error: " + str(model_err) if model_err else "uninitialized")
        drowsiness_status = "ready"
        ws_status = "available"
        camera_status = "browser_webcam"
        mode_str = "software_prototype"

    return {
        "status": "healthy" if all_ok else "degraded",
        "role": settings.DMS_ROLE,
        "services": {
            "api": "online",
            "database": "connected" if db_ok else "disconnected",
            "face_recognition": face_status,
            "drowsiness_engine": drowsiness_status,
            "websocket_pipeline": ws_status,
            "camera_interface": camera_status,
        },
        "mode": mode_str,
    }

