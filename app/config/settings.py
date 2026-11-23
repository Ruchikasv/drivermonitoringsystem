"""
Centralised configuration for the Driver Monitoring System.

All tuneable parameters live here so they can be adjusted in one place
rather than being scattered across modules.  In Phase 2 these values
may be overridden by environment variables or a .env file.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

# Project root is two levels above this file (app/config/settings.py → project root)
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent.parent

# Directory where the SQLite database file is stored.
DATA_DIR: Path = PROJECT_ROOT / "data"

# SQLite database file path.
DATABASE_PATH: Path = DATA_DIR / "drivers.db"

# Directory where InsightFace model weights are cached.
# Explicitly set to avoid issues with spaces in the workspace path.
MODEL_DIR: Path = PROJECT_ROOT / "models"

# ---------------------------------------------------------------------------
# Camera
# ---------------------------------------------------------------------------

# Index of the webcam device (0 = default built-in camera).
CAMERA_INDEX: int = int(os.getenv("DMS_CAMERA_INDEX", "0"))

# ---------------------------------------------------------------------------
# Face Recognition — InsightFace / ArcFace
# ---------------------------------------------------------------------------

# InsightFace model pack name.
# "buffalo_l" = large (best accuracy, ~300 MB).
# "buffalo_s" = small (faster, lower accuracy, ~100 MB).
INSIGHTFACE_MODEL_NAME: str = os.getenv("DMS_MODEL_NAME", "buffalo_l")

# Detection confidence threshold — faces with scores below this are ignored.
DETECTION_CONFIDENCE: float = float(os.getenv("DMS_DETECTION_CONFIDENCE", "0.50"))

# Recognition similarity threshold.
# Cosine similarity above this → positive match.
# Typical same-person scores: 0.55–0.85; different-person scores: -0.10–0.35.
# At 0.45 impostor FAR is elevated; 0.50 enforces strict identity separation.
RECOGNITION_THRESHOLD: float = float(os.getenv("DMS_RECOGNITION_THRESHOLD", "0.50"))

# Real-time face detection input resolution (width, height) for fast 15 FPS execution
FACE_DET_SIZE: tuple[int, int] = (320, 320)

# Number of consecutive matching frames required to temporally confirm driver identity
IDENTITY_CONFIRMATION_FRAMES: int = int(os.getenv("DMS_IDENTITY_CONFIRMATION_FRAMES", "2"))

# Minimum face bounding box dimension in pixels to qualify for biometric matching
MIN_FACE_SIZE_PX: int = int(os.getenv("DMS_MIN_FACE_SIZE_PX", "45"))

# Dimensionality of ArcFace embeddings (do not change unless switching models).
EMBEDDING_DIM: int = 512

# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

# Number of good-quality frames to capture during driver registration.
REGISTRATION_NUM_FRAMES: int = int(os.getenv("DMS_REG_FRAMES", "10"))

# Minimum number of successful embeddings required to proceed with registration.
REGISTRATION_MIN_FRAMES: int = int(os.getenv("DMS_REG_MIN_FRAMES", "5"))

# Delay in seconds between capture frames (allows slight pose variation).
REGISTRATION_FRAME_DELAY: float = float(os.getenv("DMS_REG_DELAY", "0.3"))

# Similarity threshold for the duplicate-driver check during registration.
# If a new enrollment embedding is this similar to an existing driver,
# a warning is issued.
DUPLICATE_DETECTION_THRESHOLD: float = float(
    os.getenv("DMS_DUPLICATE_THRESHOLD", "0.55")
)

# ---------------------------------------------------------------------------
# Drowsiness Detection Engine (Phase 2+)
# ---------------------------------------------------------------------------

# MediaPipe FatigueLSTM trained weights.
FATIGUE_LSTM_PATH: Path = MODEL_DIR / "fatigue_lstm_weights.pt"

# MediaPipe FaceLandmarker .task bundle.
FACE_LANDMARKER_PATH: Path = MODEL_DIR / "face_landmarker.task"

# Directory where drowsiness evidence screenshots are stored.
# MUST match the relative prefix returned by generate_evidence_screenshot()
# which returns 'data/evidence/{filename}' — so this must be PROJECT_ROOT/data/evidence.
EVIDENCE_DIR: Path = PROJECT_ROOT / "data" / "evidence"

# Target camera FPS for the monitoring WebSocket loop.
MONITORING_FPS: int = int(os.getenv("DMS_MONITORING_FPS", "15"))

# ---------------------------------------------------------------------------
# Environment, Database, & Deployment Configuration (Step 2)
# ---------------------------------------------------------------------------

# Environment mode: 'development', 'production', or 'test'
ENVIRONMENT: str = os.getenv("DMS_ENVIRONMENT", os.getenv("ENVIRONMENT", "development")).lower()

# Deployment role: 'standalone' (default local full system), 'edge' (local AI + cloud sync), 'cloud' (remote gateway/portal)
VALID_ROLES: set[str] = {"standalone", "edge", "cloud"}
_raw_role: str = os.getenv("DMS_ROLE", "standalone").strip().lower()
if ENVIRONMENT == "production" and _raw_role not in VALID_ROLES:
    raise RuntimeError(
        f"[CONFIGURATION ERROR] Invalid DMS_ROLE='{_raw_role}' in production mode. "
        f"Must be one of: {', '.join(sorted(VALID_ROLES))}."
    )
DMS_ROLE: str = _raw_role if _raw_role in VALID_ROLES else "standalone"

# Database connection URL:
# For SQLite (default development): sqlite:///data/drivers.db
# For PostgreSQL (production): postgresql+psycopg://user:password@host:5432/dms_db
DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{DATABASE_PATH.as_posix()}")

# ---------------------------------------------------------------------------
# Owner Authentication & Security (Step 2)
# ---------------------------------------------------------------------------

JWT_ALGORITHM: str = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))  # 24 hours
COOKIE_NAME: str = "dms_owner_token"

# Cookie security defaults: in production, default to cross-origin HTTPS (Secure=True, SameSite=none);
# in development, default to local HTTP (Secure=False, SameSite=lax).
VALID_SAMESITE: set[str] = {"lax", "strict", "none"}
_default_cookie_secure = "true" if ENVIRONMENT == "production" else "false"
COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", _default_cookie_secure).lower() in ("true", "1")

_default_cookie_samesite = "none" if ENVIRONMENT == "production" else "lax"
COOKIE_SAMESITE: str = os.getenv("COOKIE_SAMESITE", _default_cookie_samesite).strip().lower()

_DEV_FALLBACK_SECRET = "dev-insecure-secret-key-change-in-production-09823471"
JWT_SECRET: str = os.getenv("JWT_SECRET", _DEV_FALLBACK_SECRET if ENVIRONMENT != "production" else "")
CORS_ORIGINS: str = os.getenv("CORS_ORIGINS", "")



# ---------------------------------------------------------------------------
# Distraction Detection Settings
# ---------------------------------------------------------------------------

DISTRACTION_MIN_DURATION_SECONDS: float = float(
    os.getenv("DMS_DISTRACTION_MIN_DURATION", "2.0")
)
DISTRACTION_ALERT_COOLDOWN_SECONDS: float = float(
    os.getenv("DMS_DISTRACTION_COOLDOWN", "5.0")
)
DISTRACTION_PITCH_THRESHOLD_DEG: float = float(
    os.getenv("DMS_DISTRACTION_PITCH_THRESHOLD", "-10.0")
)
DISTRACTION_CONFIDENCE_THRESHOLD: float = float(
    os.getenv("DMS_DISTRACTION_CONFIDENCE_THRESHOLD", "0.35")
)
DISTRACTION_MIN_CONSISTENT_FRAMES: int = int(
    os.getenv("DMS_DISTRACTION_MIN_CONSISTENT_FRAMES", "3")
)
DISTRACTION_DETECTION_INTERVAL_FRAMES: int = int(
    os.getenv("DMS_DISTRACTION_INTERVAL_FRAMES", "3")
)
DISTRACTION_GRACE_PERIOD_SECONDS: float = float(
    os.getenv("DMS_DISTRACTION_GRACE_PERIOD", "0.4")
)

# ---------------------------------------------------------------------------
# MQ-3 Alcohol Sensor & Prototype Lockout Settings
# ---------------------------------------------------------------------------

MQ3_SERIAL_PORT: str = os.getenv("DMS_MQ3_PORT", "COM7")
MQ3_BAUD_RATE: int = int(os.getenv("DMS_MQ3_BAUD", "9600"))
MQ3_WARMUP_SECONDS: float = float(os.getenv("DMS_MQ3_WARMUP", "15.0"))
MQ3_CALIBRATION_SAMPLES: int = int(os.getenv("DMS_MQ3_CALIBRATION_SAMPLES", "10"))
MQ3_ALCOHOL_THRESHOLD: int = int(os.getenv("DMS_MQ3_THRESHOLD", "200"))
MQ3_HYSTERESIS: int = int(os.getenv("DMS_MQ3_HYSTERESIS", "30"))
MQ3_PERSISTENCE_COUNT: int = int(os.getenv("DMS_MQ3_PERSISTENCE", "3"))
MQ3_SIMULATION_MODE: bool = os.getenv("DMS_MQ3_SIMULATION", "false").lower() in ("true", "1", "yes")
OWNER_CONTACT_PHONE: str = os.getenv("DMS_OWNER_CONTACT_PHONE", "")


def validate_security_config() -> None:
    """Validate critical security configurations on backend startup."""
    # Validate deployment role
    if DMS_ROLE not in VALID_ROLES:
        if ENVIRONMENT == "production":
            raise RuntimeError(
                f"[CONFIGURATION ERROR] Invalid DMS_ROLE='{DMS_ROLE}' in production mode. "
                f"Must be one of: {', '.join(sorted(VALID_ROLES))}."
            )
        import logging
        logging.getLogger(__name__).warning(
            "Invalid DMS_ROLE='%s'; falling back to 'standalone' for development.",
            DMS_ROLE,
        )

    # Validate cookie SameSite values
    if COOKIE_SAMESITE not in VALID_SAMESITE:
        if ENVIRONMENT == "production":
            raise RuntimeError(
                f"[CONFIGURATION ERROR] Invalid COOKIE_SAMESITE='{COOKIE_SAMESITE}' in production mode. "
                f"Must be one of: {', '.join(sorted(VALID_SAMESITE))}."
            )
        import logging
        logging.getLogger(__name__).warning(
            "Invalid COOKIE_SAMESITE='%s'; falling back to 'lax' for development.",
            COOKIE_SAMESITE,
        )

    if ENVIRONMENT == "production":
        # Browsers reject SameSite=None cookies unless Secure flag is enabled
        if COOKIE_SAMESITE == "none" and not COOKIE_SECURE:
            raise RuntimeError(
                "[SECURITY ERROR] In production mode, COOKIE_SAMESITE='none' requires COOKIE_SECURE=True. "
                "Modern browsers reject cross-origin SameSite=None cookies unless transmitted over HTTPS with Secure."
            )

        if not JWT_SECRET or JWT_SECRET == _DEV_FALLBACK_SECRET:
            raise RuntimeError(
                "[SECURITY ERROR] In production mode (ENVIRONMENT=production), "
                "a secure JWT_SECRET environment variable MUST be explicitly set."
            )
        if DATABASE_URL.startswith("sqlite"):
            # Warn or enforce production database
            pass

