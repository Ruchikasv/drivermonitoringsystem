"""
Driver facial authentication REST endpoints.

POST /auth/register       Register a new driver via ArcFace face embedding
POST /auth/authenticate   Authenticate a driver by face match

Both endpoints accept base64-encoded JPEG frames captured by the browser's
MediaDevices API (getUserMedia → canvas.toDataURL → send to backend).

The ArcFace pipeline is shared with the existing scripts/register_driver.py
and scripts/authenticate_driver.py CLI tools; these endpoints wrap the same
FaceDetector + DriverRepository logic.
"""

import base64
import logging
from datetime import datetime, timezone
from typing import Optional

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.dependencies import get_current_owner
from app.config import settings
from app.database.connection import get_connection
from app.database.driver_repository import DriverRepository
from app.database.owner_repository import OwnerRecord
from app.face_recognition.comparator import find_best_match, average_embeddings, cosine_similarity
from app.face_recognition.detector import FaceDetector

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

def _get_db(conn=Depends(get_connection)):
    yield conn

# Shared detector singleton and lifecycle state
_detector: Optional[FaceDetector] = None
_model_ready: bool = False
_model_error: Optional[str] = None


def warmup_detector() -> bool:
    """Preload InsightFace model on server startup."""
    global _detector, _model_ready, _model_error
    logger.info("[AUTH MODEL] Initializing InsightFace...")
    try:
        if _detector is None:
            _detector = FaceDetector()
        _detector._ensure_model_loaded()
        _model_ready = True
        _model_error = None
        logger.info("[AUTH MODEL] InsightFace ready")
        logger.info("[AUTH MODEL] Registration service ready")
        return True
    except Exception as exc:
        _model_ready = False
        _model_error = str(exc)
        logger.error("[AUTH MODEL] InsightFace initialization failed: %s", exc)
        return False


def is_model_ready() -> tuple[bool, Optional[str]]:
    """Return whether the face recognition model is initialized and ready."""
    return _model_ready, _model_error


def _get_detector() -> FaceDetector:
    global _detector, _model_ready, _model_error
    if not _model_ready or _detector is None:
        # Attempt initialization if not ready
        success = warmup_detector()
        if not success or _detector is None:
            raise HTTPException(
                status_code=503,
                detail=f"Face recognition service is unavailable: {_model_error or 'Model initialization failed'}",
            )
    return _detector


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _decode_frame(b64_data: str) -> np.ndarray:
    """Decode a base64 JPEG string (optionally prefixed with a data-URI header)
    into a BGR numpy array."""
    if "," in b64_data:
        b64_data = b64_data.split(",", 1)[1]
    raw_bytes = base64.b64decode(b64_data)
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Invalid image data — could not decode JPEG")
    return frame


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    name: str
    frames_b64: list[str]              # 5–15 base64 JPEG frames
    phone: Optional[str] = None
    email: Optional[str] = None
    license_no: Optional[str] = None
    owner_id: Optional[int] = None


class RegisterResponse(BaseModel):
    driver_id: int
    name: str
    message: str


class AuthenticateRequest(BaseModel):
    frame_b64: str                     # single base64 JPEG frame
    owner_id: Optional[int] = None     # Fleet tenant context


class AuthenticateResponse(BaseModel):
    driver_id: int
    name: str
    similarity: float
    session_id: Optional[int] = None
    session_token: Optional[str] = None
    vehicle_id: Optional[int]
    vehicle_registration: Optional[str]
    vehicle_model: Optional[str]
    vehicle_type: Optional[str]
    message: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/register", response_model=RegisterResponse, status_code=201)
def register_driver(
    body: RegisterRequest,
    conn=Depends(_get_db),
    current_owner: OwnerRecord = Depends(get_current_owner),
):
    """
    Register a new driver strictly under the authenticated owner's tenant.

    Accepts 5–15 base64 JPEG frames from the browser camera, extracts an
    ArcFace embedding from each, averages them, and stores the result.
    Never trusts owner_id supplied by the frontend; always uses the verified owner token.
    """
    logger.info("[AUTH REGISTER] request received")

    if current_owner is None:
        raise HTTPException(
            status_code=401,
            detail="Authenticated fleet owner session is required to register a driver.",
        )

    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Driver name is required")
    if not body.frames_b64:
        raise HTTPException(status_code=400, detail="At least one frame is required")

    logger.info("[AUTH REGISTER] face samples received: %d frames", len(body.frames_b64))

    # 1. Ensure model is loaded and ready
    detector = _get_detector()
    logger.info("[AUTH REGISTER] face model ready")

    repo = DriverRepository(conn)
    owner_id = current_owner.owner_id

    # 2. Check duplicate license number if provided (strictly tenant-scoped)
    if body.license_no and body.license_no.strip():
        lic = body.license_no.strip()
        existing_by_lic = conn.execute(
            "SELECT * FROM drivers WHERE LOWER(license_no) = LOWER(?) AND is_active = 1 AND owner_id = ?",
            (lic, owner_id)
        ).fetchone()
        if existing_by_lic:
            logger.warning("[AUTH REGISTER] duplicate license_no '%s' matches driver_id %s for owner %s", lic, existing_by_lic["driver_id"], owner_id)
            raise HTTPException(
                status_code=409,
                detail=f"Driving license '{lic}' is already registered to driver '{existing_by_lic['name']}' (ID #{existing_by_lic['driver_id']}) in this fleet.",
            )

    # 3. Process frames and extract embeddings
    embeddings = []
    for idx, b64 in enumerate(body.frames_b64):
        try:
            frame = _decode_frame(b64)
            face = detector.detect_single_face(frame)
            if face is not None:
                embeddings.append(face.embedding)
        except HTTPException:
            raise
        except Exception as err:
            logger.warning("[AUTH REGISTER] error extracting face from frame %d: %s", idx, err)
            continue

    if not embeddings:
        logger.warning("[AUTH REGISTER] no face detected in any of the %d provided frames", len(body.frames_b64))
        raise HTTPException(
            status_code=422,
            detail="No face detected in any of the provided frames. "
                   "Please ensure the driver is facing the camera with good lighting.",
        )

    # 4. Average embeddings and normalize
    avg_emb = average_embeddings(embeddings)
    logger.info("[AUTH REGISTER] face embedding generated")

    # 5. Check duplicate face biometrics against registered drivers belonging ONLY to the current owner
    owner_drivers = repo.get_all_drivers(owner_id=owner_id)
    for existing in owner_drivers:
        if existing.face_embedding is None:
            continue
        sim = cosine_similarity(avg_emb, existing.face_embedding)
        if sim >= settings.DUPLICATE_DETECTION_THRESHOLD:
            logger.warning(
                "[AUTH REGISTER] duplicate biometrics detected for owner %s: matches driver '%s' (ID %d) with similarity %.3f",
                owner_id, existing.name, existing.driver_id, sim
            )
            raise HTTPException(
                status_code=409,
                detail=f"Driver '{existing.name}' (ID #{existing.driver_id}) is already registered with matching facial biometrics (similarity: {sim:.2f}).",
            )

    # 6. Database insert scoped strictly to authenticated owner
    logger.info("[AUTH REGISTER] database insert started for owner %s", owner_id)
    driver_id = repo.add_driver(
        name=body.name.strip(),
        embedding=avg_emb,
        phone=body.phone.strip() if body.phone else None,
        email=body.email.strip() if body.email else None,
        license_no=body.license_no.strip() if body.license_no else None,
        owner_id=owner_id,
    )
    logger.info("[AUTH REGISTER] database insert completed")

    resp = RegisterResponse(
        driver_id=driver_id,
        name=body.name.strip(),
        message=f"Driver '{body.name.strip()}' registered successfully (ID #{driver_id}). "
                f"Used {len(embeddings)}/{len(body.frames_b64)} biometric frames.",
    )
    logger.info("[AUTH REGISTER] response returned")
    return resp


@router.post("/authenticate", response_model=AuthenticateResponse)
def authenticate_driver(
    body: AuthenticateRequest,
    conn=Depends(_get_db),
    current_owner: OwnerRecord = Depends(get_current_owner),
):
    """
    Authenticate a driver from a single captured frame strictly scoped to the
    authenticated fleet owner's registered drivers.

    Never trusts owner_id supplied by the frontend; always derives tenant scope
    from the verified owner token/session.
    """
    if current_owner is None:
        raise HTTPException(
            status_code=401,
            detail="Authenticated fleet owner session is required for driver authentication.",
        )

    tenant_owner_id = current_owner.owner_id

    frame = _decode_frame(body.frame_b64)
    detector = _get_detector()
    face = detector.detect_single_face(frame)
    emb = face.embedding if face is not None else None

    if emb is None:
        raise HTTPException(
            status_code=422,
            detail="No face detected in the provided frame. "
                   "Please ensure the driver is facing the camera with good lighting.",
        )

    repo = DriverRepository(conn)
    all_drivers = repo.get_all_drivers(owner_id=tenant_owner_id)

    if not all_drivers:
        raise HTTPException(
            status_code=404,
            detail="No active drivers registered under this fleet operator.",
        )

    auth_result = find_best_match(emb, all_drivers)

    if not auth_result.is_match:
        raise HTTPException(
            status_code=401,
            detail="Face not recognised in this fleet operator's drivers. Please ensure your face is fully visible or register first.",
        )

    driver_id = auth_result.driver_id
    name = auth_result.driver_name
    similarity = auth_result.similarity

    # Fetch the driver's current vehicle assignment
    from app.database.vehicle_repository import VehicleRepository
    from app.database.monitoring_repository import MonitoringRepository

    driver_owner_id = tenant_owner_id

    v_repo = VehicleRepository(conn)
    assignment = v_repo.get_current_assignment(driver_id, owner_id=driver_owner_id)

    vehicle_id = None
    vehicle_registration = None
    vehicle_model = None
    vehicle_type = None

    if assignment:
        vehicle = v_repo.get_vehicle_by_id(assignment.vehicle_id, owner_id=driver_owner_id)
        if vehicle:
            vehicle_id = vehicle.vehicle_id
            vehicle_registration = vehicle.registration_number
            vehicle_model = vehicle.model
            vehicle_type = vehicle.vehicle_type

    # Enforce alcohol prototype lockout
    from app.hardware.alcohol_sensor import mq3_serial_reader
    if mq3_serial_reader.is_locked():
        raise HTTPException(
            status_code=423,
            detail="VEHICLE OPERATION LOCKED OUT: Potential alcohol detected. Trip start is restricted pending authorized owner resolution.",
        )

    # Start or retrieve active monitoring session with session_token
    m_repo = MonitoringRepository(conn)
    session_id = m_repo.create_session(driver_id=driver_id, vehicle_id=vehicle_id, owner_id=driver_owner_id)
    session_rec = m_repo.get_session(session_id, owner_id=driver_owner_id)
    session_token = session_rec.session_token if session_rec else None

    return AuthenticateResponse(
        driver_id=driver_id,
        name=name,
        similarity=round(float(similarity), 4),
        session_id=session_id,
        session_token=session_token,
        vehicle_id=vehicle_id,
        vehicle_registration=vehicle_registration,
        vehicle_model=vehicle_model,
        vehicle_type=vehicle_type,
        message=(
            f"Welcome, {name}! Vehicle: {vehicle_registration or 'Not assigned'}"
        ),
    )

