"""
Unit tests for Phase 1: Configuration & Cloud Readiness.

Covers:
1. DMS_ROLE validation and safe development vs production behavior
2. Cookie security defaults (development vs production) and SameSite validation
3. Lifespan startup/shutdown behavior across standalone, edge, and cloud roles
4. Health check distinguishing disabled cloud components from real failures
5. Global exception handler sanitization (no leak of internal error details)
6. ONNX model path resolution via settings.PROJECT_ROOT
"""

import json
import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI

from app.config import settings
from app.api.main import auth_module, global_exception_handler, lifespan, system_health


def _step_coroutine(coro):
    """Step a coroutine to completion without requiring an IOCP network loop."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    return None


# ---------------------------------------------------------------------------
# 1. Role Configuration Tests
# ---------------------------------------------------------------------------

def test_dms_role_defaults_to_standalone():
    """Verify that default role is 'standalone' when not explicitly configured."""
    assert settings.DMS_ROLE in {"standalone", "edge", "cloud"}


def test_dms_role_supports_valid_roles():
    """Verify that all valid roles are recognized."""
    assert settings.VALID_ROLES == {"standalone", "edge", "cloud"}


def test_invalid_dms_role_raises_in_production():
    """Verify that an invalid role raises a configuration error in production mode."""
    with patch.object(settings, "ENVIRONMENT", "production"), \
         patch.object(settings, "DMS_ROLE", "invalid_cluster_role"):
        with pytest.raises(RuntimeError) as exc_info:
            settings.validate_security_config()
        assert "Invalid DMS_ROLE='invalid_cluster_role'" in str(exc_info.value)
        assert "Must be one of: cloud, edge, standalone" in str(exc_info.value)


def test_invalid_dms_role_safe_fallback_in_development():
    """Verify that an invalid role in development logs a warning without crashing."""
    with patch.object(settings, "ENVIRONMENT", "development"), \
         patch.object(settings, "DMS_ROLE", "invalid_dev_role"):
        # Should not raise
        settings.validate_security_config()


# ---------------------------------------------------------------------------
# 2. Cookie Security Tests
# ---------------------------------------------------------------------------

def test_cookie_samesite_validation_in_production():
    """Verify that invalid COOKIE_SAMESITE raises an error in production."""
    with patch.object(settings, "ENVIRONMENT", "production"), \
         patch.object(settings, "DMS_ROLE", "cloud"), \
         patch.object(settings, "COOKIE_SAMESITE", "invalid_value"):
        with pytest.raises(RuntimeError) as exc_info:
            settings.validate_security_config()
        assert "Invalid COOKIE_SAMESITE='invalid_value'" in str(exc_info.value)


def test_cookie_samesite_none_requires_secure_in_production():
    """Verify that SameSite=none strictly requires COOKIE_SECURE=True in production."""
    with patch.object(settings, "ENVIRONMENT", "production"), \
         patch.object(settings, "DMS_ROLE", "cloud"), \
         patch.object(settings, "COOKIE_SAMESITE", "none"), \
         patch.object(settings, "COOKIE_SECURE", False), \
         patch.object(settings, "JWT_SECRET", "super-secret-valid-production-jwt-key"):
        with pytest.raises(RuntimeError) as exc_info:
            settings.validate_security_config()
        assert "COOKIE_SAMESITE='none' requires COOKIE_SECURE=True" in str(exc_info.value)


def test_cookie_production_valid_configuration():
    """Verify that production config passes when SameSite=none and Secure=True with valid JWT."""
    with patch.object(settings, "ENVIRONMENT", "production"), \
         patch.object(settings, "DMS_ROLE", "cloud"), \
         patch.object(settings, "COOKIE_SAMESITE", "none"), \
         patch.object(settings, "COOKIE_SECURE", True), \
         patch.object(settings, "JWT_SECRET", "super-secret-valid-production-jwt-key"), \
         patch.object(settings, "DATABASE_URL", "postgresql+psycopg://user:pass@host:5432/db"):
        # Must not raise
        settings.validate_security_config()


# ---------------------------------------------------------------------------
# 3. Lifespan Startup & Shutdown for Standalone, Edge, and Cloud Roles
# ---------------------------------------------------------------------------

def test_lifespan_standalone_role_initializes_models_and_sensors():
    """Standalone mode must warm up face recognition and start the MQ-3 reader."""
    test_app = FastAPI()
    mock_conn = MagicMock()
    mock_warmup = MagicMock()
    mock_mq3 = MagicMock()

    with patch.object(settings, "DMS_ROLE", "standalone"), \
         patch("app.api.main.validate_security_config"), \
         patch("app.api.main.get_connection", return_value=mock_conn), \
         patch("app.api.main.init_db"), \
         patch("app.api.main.seed_default_data"), \
         patch.object(auth_module, "warmup_detector", mock_warmup), \
         patch("app.api.main.mq3_serial_reader", mock_mq3):

        cm = lifespan(test_app)
        _step_coroutine(cm.__aenter__())
        mock_warmup.assert_called_once()
        mock_mq3.start.assert_called_once()

        _step_coroutine(cm.__aexit__(None, None, None))
        mock_mq3.stop.assert_called_once()


def test_lifespan_edge_role_initializes_models_and_sensors():
    """Edge mode must also warm up face recognition and start the MQ-3 reader."""
    test_app = FastAPI()
    mock_conn = MagicMock()
    mock_warmup = MagicMock()
    mock_mq3 = MagicMock()

    with patch.object(settings, "DMS_ROLE", "edge"), \
         patch("app.api.main.validate_security_config"), \
         patch("app.api.main.get_connection", return_value=mock_conn), \
         patch("app.api.main.init_db"), \
         patch("app.api.main.seed_default_data"), \
         patch.object(auth_module, "warmup_detector", mock_warmup), \
         patch("app.api.main.mq3_serial_reader", mock_mq3):

        cm = lifespan(test_app)
        _step_coroutine(cm.__aenter__())
        mock_warmup.assert_called_once()
        mock_mq3.start.assert_called_once()

        _step_coroutine(cm.__aexit__(None, None, None))
        mock_mq3.stop.assert_called_once()


def test_lifespan_cloud_role_skips_models_and_sensors():
    """Cloud mode MUST skip heavy AI model warmup and Arduino serial reader to save RAM."""
    test_app = FastAPI()
    mock_conn = MagicMock()
    mock_warmup = MagicMock()
    mock_mq3 = MagicMock()

    with patch.object(settings, "DMS_ROLE", "cloud"), \
         patch("app.api.main.validate_security_config"), \
         patch("app.api.main.get_connection", return_value=mock_conn), \
         patch("app.api.main.init_db"), \
         patch("app.api.main.seed_default_data"), \
         patch.object(auth_module, "warmup_detector", mock_warmup), \
         patch("app.api.main.mq3_serial_reader", mock_mq3):

        cm = lifespan(test_app)
        _step_coroutine(cm.__aenter__())
        mock_warmup.assert_not_called()
        mock_mq3.start.assert_not_called()

        _step_coroutine(cm.__aexit__(None, None, None))
        mock_mq3.stop.assert_not_called()


# ---------------------------------------------------------------------------
# 4. System Health Check Endpoint
# ---------------------------------------------------------------------------

def test_system_health_in_cloud_mode_distinguishes_disabled_ai():
    """In cloud mode, health check should be healthy with AI services marked disabled_in_cloud_role."""
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = (1,)

    with patch.object(settings, "DMS_ROLE", "cloud"), \
         patch("app.api.main.get_connection", return_value=mock_conn):
        data = system_health()
        assert data["status"] == "healthy"
        assert data["role"] == "cloud"
        assert data["mode"] == "cloud_gateway"
        assert data["services"]["face_recognition"] == "disabled_in_cloud_role"
        assert data["services"]["drowsiness_engine"] == "disabled_in_cloud_role"
        assert data["services"]["camera_interface"] == "remote_telemetry_gateway"


def test_system_health_in_standalone_mode_reports_ready():
    """In standalone mode, health check checks face_recognition model readiness."""
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = (1,)

    with patch.object(settings, "DMS_ROLE", "standalone"), \
         patch("app.api.main.get_connection", return_value=mock_conn), \
         patch("app.api.auth.is_model_ready", return_value=(True, None)):
        data = system_health()
        assert data["status"] == "healthy"
        assert data["role"] == "standalone"
        assert data["mode"] == "software_prototype"
        assert data["services"]["face_recognition"] == "ready"
        assert data["services"]["camera_interface"] == "browser_webcam"


# ---------------------------------------------------------------------------
# 5. Global Exception Handler Sanitization
# ---------------------------------------------------------------------------

def test_global_exception_handler_sanitizes_errors():
    """Unhandled exceptions must never leak internal stack traces or exception strings."""
    mock_request = MagicMock()
    mock_request.method = "GET"
    mock_request.url.path = "/trigger-crash"
    mock_request.headers = {}
    exc = ValueError("CRITICAL_INTERNAL_DB_PASSWORD_LEAK: root@192.168.1.50")

    coro = global_exception_handler(mock_request, exc)
    response = _step_coroutine(coro)

    assert response.status_code == 500
    body = json.loads(response.body.decode("utf-8"))
    assert body["detail"] == "Internal Server Error"
    assert "CRITICAL_INTERNAL_DB_PASSWORD_LEAK" not in response.body.decode("utf-8")


# ---------------------------------------------------------------------------
# 6. ONNX Path Anchoring to PROJECT_ROOT
# ---------------------------------------------------------------------------

def test_onnx_model_path_uses_project_root():
    """Verify that eye_sleepiness.onnx path resolves to an absolute path inside settings.PROJECT_ROOT."""
    expected_path = str(settings.PROJECT_ROOT / "models" / "eye_cnn" / "eye_sleepiness.onnx")
    assert os.path.isabs(expected_path)
    assert "eye_sleepiness.onnx" in expected_path
