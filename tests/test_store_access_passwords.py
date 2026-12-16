from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from src.features.stores.infrastructure.routers.inventory_router import (
    AdminStoreCreateDTO,
    StoreAccessLoginDTO,
    StoreAccessPasswordChangeDTO,
    _hash_password,
    _password_matches,
    cambiar_clave_comercio,
    crear_comercio_admin,
    generar_clave_temporal,
    ingresar_comercio,
    validar_acceso_comercio,
)


def test_store_password_hash_is_salted_and_verifiable():
    password = "una-clave-segura-por-comercio"
    first_salt, first_hash = _hash_password(password)
    second_salt, second_hash = _hash_password(password)

    assert first_salt != second_salt
    assert first_hash != second_hash
    assert _password_matches(password, first_salt, first_hash)
    assert not _password_matches("otra-clave", first_salt, first_hash)


class _FakeQuery:
    def __init__(self, client, table):
        self.client = client
        self.table = table
        self.operation = "select"
        self.values = {}
        self.filters = []
        self.returning = False
        self.is_single = False
        self.limit_count = None

    def select(self, _columns):
        self.returning = True
        return self

    def eq(self, column, value):
        self.filters.append((column, value, False))
        return self

    def is_(self, column, value):
        self.filters.append((column, value, True))
        return self

    def maybe_single(self):
        self.is_single = True
        return self

    def limit(self, count):
        self.limit_count = count
        return self

    def single(self):
        self.is_single = True
        return self

    def update(self, values):
        self.operation = "update"
        self.values = values
        return self

    def upsert(self, values, on_conflict=None):
        self.operation = "upsert"
        self.values = values
        self.conflict = on_conflict
        return self

    def insert(self, values):
        self.operation = "insert"
        self.values = values
        return self

    def execute(self):
        rows = self.client.tables[self.table]
        matched = [
            row for row in rows
            if all(
                (row.get(column) is None if is_null and value == "null" else row.get(column) == value)
                for column, value, is_null in self.filters
            )
        ]
        if self.operation == "select":
            result = deepcopy(matched)
        elif self.operation == "update":
            for row in matched:
                row.update(self.values)
            result = deepcopy(matched) if self.returning else []
        elif self.operation == "upsert":
            key = self.conflict or "id"
            row = next((item for item in rows if item.get(key) == self.values.get(key)), None)
            if row:
                row.update(self.values)
            else:
                rows.append(dict(self.values))
            result = []
        else:
            row = dict(self.values)
            row.setdefault("id", "18cb9242-6086-41fa-8a58-c57ccdbd9130")
            rows.append(row)
            result = [deepcopy(row)]
        if self.limit_count is not None:
            result = result[:self.limit_count]
        if self.is_single:
            result = result[0] if result else None
        return SimpleNamespace(data=result)


class _FakeSupabase:
    def __init__(self, store_id):
        self.tables = {
            "stores": [{"id": store_id, "status": "approved", "inventory_enabled": False}],
            "cities": [{"name": "Trelew"}],
            "store_access_credentials": [],
            "store_access_sessions": [],
        }

    def table(self, name):
        return _FakeQuery(self, name)


def _request() -> Request:
    return Request({
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
    })


def test_temporary_password_requires_change_and_supports_independent_sessions(monkeypatch):
    from src.features.stores.infrastructure.routers import inventory_router

    store_id = "b5c878d7-c5f9-43a8-93e1-dc44f0a6bc43"
    admin_email = "admin@example.com"
    supabase = _FakeSupabase(store_id)
    monkeypatch.setattr(inventory_router, "get_supabase_admin_client", lambda: supabase)
    monkeypatch.setattr(inventory_router, "_validar_admin", lambda *_args: admin_email)

    issued = generar_clave_temporal(store_id, _request())["data"]
    assert issued["admin_email"] == admin_email

    first_login = ingresar_comercio(
        store_id,
        StoreAccessLoginDTO(email=admin_email, password=issued["temporary_password"]),
        _request(),
    )["data"]
    assert first_login["must_change_password"] is True
    with pytest.raises(HTTPException) as repeated_login:
        ingresar_comercio(
            store_id,
            StoreAccessLoginDTO(email=admin_email, password=issued["temporary_password"]),
            _request(),
        )
    assert repeated_login.value.status_code == 401

    changed = cambiar_clave_comercio(
        store_id,
        StoreAccessPasswordChangeDTO(
            change_token=first_login["change_token"],
            new_password="a-unique-store-password-2026",
        ),
    )["data"]
    assert changed["store_id"] == store_id

    first_session = ingresar_comercio(
        store_id,
        StoreAccessLoginDTO(email=admin_email, password="a-unique-store-password-2026"),
        _request(),
    )["data"]
    second_session = ingresar_comercio(
        store_id,
        StoreAccessLoginDTO(email=admin_email, password="a-unique-store-password-2026"),
        _request(),
    )["data"]
    assert first_session["store_access_token"] != second_session["store_access_token"]
    assert validar_acceso_comercio(store_id, first_session["store_access_token"])["data"]["store_id"] == store_id
    assert validar_acceso_comercio(store_id, second_session["store_access_token"])["data"]["store_id"] == store_id


def test_admin_create_store_persists_approved_store_and_rejects_duplicates(monkeypatch):
    from src.features.stores.infrastructure.routers import inventory_router

    supabase = _FakeSupabase("b5c878d7-c5f9-43a8-93e1-dc44f0a6bc43")
    supabase.tables["stores"] = []
    monkeypatch.setattr(inventory_router, "get_supabase_admin_client", lambda: supabase)
    monkeypatch.setattr(inventory_router, "_validar_admin", lambda *_args: "admin@example.com")
    payload = AdminStoreCreateDTO(
        name="Repuestos Centro Trelew",
        address="San Martín 450, Trelew",
        city="Trelew",
        cuit="30-68492019-3",
        contact_name="Carlos Martínez",
        phone="+5492804000000",
        bank_alias="repuestos.centro",
        bank_cbu="1234567890123456789012",
    )

    created = crear_comercio_admin(payload, _request())["data"]
    assert created["name"] == payload.name
    assert created["status"] == "approved"
    assert supabase.tables["stores"][0]["cuit"] == "30684920193"
    assert supabase.tables["stores"][0]["bank_alias"] == "repuestos.centro"

    with pytest.raises(HTTPException) as duplicate:
        crear_comercio_admin(payload, _request())
    assert duplicate.value.status_code == 409


def test_admin_create_store_reports_missing_supabase_response(monkeypatch):
    from src.features.stores.infrastructure.routers import inventory_router

    class _NoResponseQuery(_FakeQuery):
        def execute(self):
            return None

    class _NoResponseSupabase(_FakeSupabase):
        def table(self, name):
            return _NoResponseQuery(self, name)

    store_id = "b5c878d7-c5f9-43a8-93e1-dc44f0a6bc43"
    monkeypatch.setattr(inventory_router, "get_supabase_admin_client", lambda: _NoResponseSupabase(store_id))
    monkeypatch.setattr(inventory_router, "_validar_admin", lambda *_args: "admin@example.com")
    payload = AdminStoreCreateDTO(
        name="Repuestos Nuevo",
        address="San Martín 450, Trelew",
        city="Trelew",
        cuit="30-68492019-3",
        contact_name="Carlos Martínez",
        phone="+5492804000000",
    )

    with pytest.raises(HTTPException) as error:
        crear_comercio_admin(payload, _request())

    assert error.value.status_code == 500
    assert "validar la ciudad" in error.value.detail
    assert "NoneType" not in error.value.detail


def test_admin_create_store_checks_authentication_before_rate_limit(monkeypatch):
    from src.features.stores.infrastructure.routers import inventory_router

    def reject_admin(*_args):
        raise HTTPException(status_code=401, detail="Sesión inválida.")

    def rate_limit_must_not_run(*_args, **_kwargs):
        raise AssertionError("El rate limit no debe consumir intentos no autenticados.")

    monkeypatch.setattr(inventory_router, "_validar_admin", reject_admin)
    monkeypatch.setattr(inventory_router, "limitar", rate_limit_must_not_run)
    payload = AdminStoreCreateDTO(
        name="Repuestos Nuevo",
        address="San Martín 450, Trelew",
        city="Trelew",
        cuit="30-68492019-3",
        contact_name="Carlos Martínez",
        phone="+5492804000000",
    )

    with pytest.raises(HTTPException) as error:
        crear_comercio_admin(payload, _request())

    assert error.value.status_code == 401


def test_store_login_without_issued_credential_returns_clear_unauthorized(monkeypatch):
    from src.features.stores.infrastructure.routers import inventory_router

    store_id = "b5c878d7-c5f9-43a8-93e1-dc44f0a6bc43"

    class _MissingCredentialQuery(_FakeQuery):
        def execute(self):
            if self.table == "store_access_credentials":
                return None
            return super().execute()

    class _SupabaseWithoutCredentials(_FakeSupabase):
        def table(self, name):
            return _MissingCredentialQuery(self, name)

    monkeypatch.setattr(
        inventory_router,
        "get_supabase_admin_client",
        lambda: _SupabaseWithoutCredentials(store_id),
    )

    with pytest.raises(HTTPException) as error:
        ingresar_comercio(
            store_id,
            StoreAccessLoginDTO(email="admin@example.com", password="temporary-password"),
            _request(),
        )

    assert error.value.status_code == 401
    assert "Emitir clave" in error.value.detail
