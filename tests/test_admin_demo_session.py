import time

import pytest
from fastapi import HTTPException, Request

from src.features.auth_registro.infrastructure.routers import auth_router
from src.shared_kernel.infrastructure.security import rate_limit


def _request() -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/auth/admin-demo/verificar-pin",
        "headers": [],
        "client": ("192.0.2.90", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
        "query_string": b"",
    })


@pytest.mark.asyncio
async def test_admin_session_remains_valid_without_process_local_session(monkeypatch):
    email = "admin.comodoro@toolbox.dev"
    monkeypatch.setenv("ADMIN_DEMO_SESSION_SECRET", "test-session-secret-with-sufficient-entropy")
    auth_router._ADMIN_PINS[email] = [("123456", time.time() + 600, 0)]

    try:
        response = await auth_router.verificar_pin_admin(
            auth_router.AdminDemoVerificarPinDTO(email=email, pin="123456"),
            _request(),
        )
        token = response["data"]["admin_token"]

        assert auth_router.validar_sesion_admin_demo(token) == email
    finally:
        auth_router._ADMIN_PINS.pop(email, None)
        rate_limit._registros.clear()


def test_admin_session_rejects_tampered_signature(monkeypatch):
    monkeypatch.setenv("ADMIN_DEMO_SESSION_SECRET", "test-session-secret-with-sufficient-entropy")
    token = auth_router._crear_token_sesion_admin("admin.comodoro@toolbox.dev")
    payload, signature = token.split(".")
    tampered_signature = f"{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"

    with pytest.raises(HTTPException) as error:
        auth_router.validar_sesion_admin_demo(f"{payload}.{tampered_signature}")

    assert error.value.status_code == 401


def test_admin_session_rejects_malformed_token(monkeypatch):
    monkeypatch.setenv("ADMIN_DEMO_SESSION_SECRET", "test-session-secret-with-sufficient-entropy")

    with pytest.raises(HTTPException) as error:
        auth_router.validar_sesion_admin_demo("malformed.token!")

    assert error.value.status_code == 401
