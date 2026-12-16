"""Inventario del vendedor habilitado por Administración."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.rate_limit import limitar

router = APIRouter(prefix="/stores", tags=["Store Inventory"])


class InventoryEnabledDTO(BaseModel):
    enabled: bool


class AdminStoreCreateDTO(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    address: str = Field(min_length=4, max_length=500)
    city: str = Field(min_length=2, max_length=100)
    cuit: str = Field(min_length=11, max_length=16)
    contact_name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=6, max_length=40)
    bank_alias: str | None = Field(default=None, max_length=120)
    bank_cbu: str | None = Field(default=None, min_length=22, max_length=22, pattern=r"^\d{22}$")


class AutoSaveDTO(BaseModel):
    enabled: bool


class InventoryItemDTO(BaseModel):
    part_name: str = Field(min_length=1, max_length=160)
    brand: str | None = Field(default=None, max_length=100)
    part_number: str | None = Field(default=None, max_length=100)
    vehicle: str | None = Field(default=None, max_length=160)
    price: float = Field(ge=0, le=9999999999)
    quantity: int = Field(ge=0, le=2147483647)
    source: str = Field(default="basic", pattern=r"^(shared|basic)$")
    photo_url: str | None = Field(default=None, max_length=2048)


class StoreAccessLoginDTO(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class StoreAccessPasswordChangeDTO(BaseModel):
    change_token: str = Field(min_length=20, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_STORE_PASSWORD_N = 2**14


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_STORE_PASSWORD_N,
        r=8,
        p=1,
        dklen=64,
    )
    return salt.hex(), digest.hex()


def _password_matches(password: str, salt_hex: str, expected_hash: str) -> bool:
    salt = bytes.fromhex(salt_hex)
    _, actual_hash = _hash_password(password, salt)
    return hmac.compare_digest(actual_hash, expected_hash)


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _require_supabase_response(response: Any, operation: str) -> Any:
    if response is None:
        raise RuntimeError(f"Supabase no devolvió respuesta al {operation}.")
    return response


def _tienda(store_id: str, require_enabled: bool = True) -> dict[str, Any]:
    try:
        UUID(store_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="No existe esa tienda.")
    try:
        result = _require_supabase_response((
            get_supabase_admin_client()
            .table("stores")
            .select("id, status, inventory_enabled")
            .eq("id", store_id)
            .maybe_single()
            .execute()
        ), "consultar el comercio")
    except Exception as error:
        raise _error_db(error)
    if not result.data:
        raise HTTPException(status_code=404, detail="No existe esa tienda.")
    if result.data.get("status") != "approved" or (require_enabled and not result.data.get("inventory_enabled")):
        raise HTTPException(status_code=403, detail="Administración todavía no habilitó Mi Stock para esta tienda.")
    return result.data


def _validar_admin(x_admin_demo_token: str | None, authorization: str | None) -> str:
    from src.features.auth_registro.infrastructure.routers.auth_router import validar_sesion_admin_demo

    sesion_demo_invalida = False
    if x_admin_demo_token:
        try:
            return validar_sesion_admin_demo(x_admin_demo_token).strip().lower()
        except HTTPException:
            sesion_demo_invalida = True

    scheme, _, bearer = (authorization or "").partition(" ")
    token = bearer.strip() if scheme.lower() == "bearer" else ""
    if not token:
        detail = (
            "La sesión de administrador venció o no es válida. Volvé a autenticarte como administrador."
            if sesion_demo_invalida
            else "Iniciá sesión como administrador."
        )
        raise HTTPException(status_code=401, detail=detail)
    try:
        client = get_supabase_admin_client()
        response = client.auth.get_user(token)
        user = getattr(response, "user", None)
        if not user:
            raise ValueError("usuario no encontrado")
        profile = client.table("profiles").select("role, email").eq("id", user.id).maybe_single().execute()
    except Exception:
        raise HTTPException(status_code=401, detail="La sesión de administrador venció. Volvé a ingresar.")
    if not profile.data or (profile.data.get("role") or "").lower() != "admin":
        raise HTTPException(status_code=403, detail="Solo Administración puede habilitar Mi Stock.")
    email = (profile.data.get("email") or getattr(user, "email", "") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=401, detail="No se pudo identificar el correo de Administración.")
    return email


def _error_db(error: Exception) -> HTTPException:
    message = str(error)
    if "admin_created_store" in message or "PGRST204" in message:
        return HTTPException(status_code=409, detail="Falta aplicar la migración 16 de altas administrativas de comercios en Supabase.")
    if "store_access_credentials" in message or "store_access_sessions" in message:
        return HTTPException(status_code=409, detail="Falta aplicar la migración 15 de acceso por comercio en Supabase.")
    if "vendor_inventory" in message or "PGRST205" in message or "42P01" in message:
        return HTTPException(status_code=409, detail="Falta aplicar la migración 13 de Mi Stock en Supabase.")
    if "inventory_enabled" in message or "PGRST204" in message:
        return HTTPException(status_code=409, detail="Falta aplicar la migración 14 de habilitación de Mi Stock en Supabase.")
    return HTTPException(status_code=500, detail=f"No se pudo completar la operación de Mi Stock: {message}")


@router.post("")
def crear_comercio_admin(
    payload: AdminStoreCreateDTO,
    request: Request,
    x_admin_demo_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    _validar_admin(x_admin_demo_token, authorization)
    limitar(request, maximo=30, ambito="admin-crear-comercio")
    name = payload.name.strip()
    address = payload.address.strip()
    city = payload.city.strip()
    contact_name = payload.contact_name.strip()
    phone = payload.phone.strip()
    cuit_digits = re.sub(r"\D", "", payload.cuit)
    if len(cuit_digits) != 11:
        raise HTTPException(status_code=400, detail="El CUIT debe tener 11 dígitos.")
    if payload.bank_cbu and not re.fullmatch(r"\d{22}", payload.bank_cbu):
        raise HTTPException(status_code=400, detail="El CBU debe contener exactamente 22 dígitos.")

    supabase = get_supabase_admin_client()
    try:
        city_result = _require_supabase_response(
            supabase.table("cities").select("name").eq("name", city).limit(1).execute(),
            "validar la ciudad",
        )
        if not city_result.data:
            raise HTTPException(status_code=400, detail="La ciudad seleccionada no existe en la configuración de Supabase.")
        duplicate = _require_supabase_response((
            supabase.table("stores").select("id")
            .eq("name", name).eq("city", city).limit(1).execute()
        ), "comprobar si el comercio ya existe")
        if duplicate.data:
            raise HTTPException(status_code=409, detail="Ya existe un comercio con ese nombre en esa ciudad.")
        duplicate_cuit = _require_supabase_response((
            supabase.table("stores").select("id")
            .eq("cuit", cuit_digits).limit(1).execute()
        ), "comprobar si el CUIT ya está registrado")
        if duplicate_cuit.data:
            raise HTTPException(status_code=409, detail="Ya existe un comercio registrado con ese CUIT.")
        result = _require_supabase_response((
            supabase.table("stores")
            .insert({
                "name": name,
                "address": address,
                "city": city,
                "status": "approved",
                "approved_at": datetime.now(timezone.utc).isoformat(),
                "admin_created_store": True,
                "cuit": cuit_digits,
                "contact_name": contact_name,
                "phone": phone,
                "bank_alias": payload.bank_alias.strip() if payload.bank_alias else None,
                "bank_cbu": payload.bank_cbu,
                "bank_holder": contact_name,
                "bank_updated_at": datetime.now(timezone.utc).isoformat()
                    if payload.bank_alias or payload.bank_cbu else None,
            })
            .select("id, owner_id, name, address, city, status, bank_holder, bank_alias, bank_cbu, bank_updated_at, inventory_enabled")
            .single().execute()
        ), "crear el comercio")
        if not result.data:
            raise RuntimeError("Supabase no devolvió los datos del comercio creado.")
    except HTTPException:
        raise
    except Exception as error:
        if "23505" in str(error):
            raise HTTPException(status_code=409, detail="Ya existe un comercio registrado con ese CUIT.")
        raise _error_db(error)
    return {"success": True, "data": result.data}


@router.patch("/{store_id}/inventory/enabled")
def cambiar_habilitacion(
    store_id: str,
    payload: InventoryEnabledDTO,
    x_admin_demo_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    _validar_admin(x_admin_demo_token, authorization)
    _tienda(store_id, require_enabled=False)
    try:
        result = _require_supabase_response((
            get_supabase_admin_client().table("stores")
            .update({"inventory_enabled": payload.enabled})
            .eq("id", store_id).select("id").execute()
        ), "actualizar la habilitación de Mi Stock")
        if not result.data:
            raise HTTPException(status_code=404, detail="No existe esa tienda.")
        return {"success": True, "data": {"inventory_enabled": payload.enabled}}
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)


@router.post("/{store_id}/access/temporary-password")
def generar_clave_temporal(
    store_id: str,
    request: Request,
    x_admin_demo_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    limitar(request, maximo=10)
    admin_email = _validar_admin(x_admin_demo_token, authorization)
    _tienda(store_id, require_enabled=False)
    now = datetime.now(timezone.utc)
    temporary_password = secrets.token_urlsafe(18)
    salt, password_hash = _hash_password(temporary_password)
    expires_at = now + timedelta(hours=24)
    supabase = get_supabase_admin_client()
    try:
        supabase.table("store_access_sessions").update(
            {"revoked_at": now.isoformat()}
        ).eq("store_id", store_id).is_("revoked_at", "null").execute()
        supabase.table("store_access_credentials").upsert(
            {
                "store_id": store_id,
                "admin_email": admin_email,
                "password_salt": salt,
                "password_hash": password_hash,
                "must_change_password": True,
                "expires_at": expires_at.isoformat(),
                "temporary_password_used_at": None,
                "failed_attempts": 0,
                "locked_until": None,
                "password_change_token_hash": None,
                "password_change_expires_at": None,
                "updated_at": now.isoformat(),
            },
            on_conflict="store_id",
        ).execute()
    except Exception as error:
        raise _error_db(error)
    return {
        "success": True,
        "data": {
            "admin_email": admin_email,
            "temporary_password": temporary_password,
            "expires_at": expires_at.isoformat(),
        },
    }


@router.post("/{store_id}/access/login")
def ingresar_comercio(store_id: str, payload: StoreAccessLoginDTO, request: Request):
    limitar(request, maximo=8)
    _tienda(store_id, require_enabled=False)
    email = payload.email.strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Correo o contraseña incorrectos.")

    supabase = get_supabase_admin_client()
    try:
        result = (
            supabase.table("store_access_credentials").select("*")
            .eq("store_id", store_id).maybe_single().execute()
        )
    except Exception as error:
        raise _error_db(error)
    credential = result.data if result is not None else None
    if not credential:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Este comercio todavía no tiene una contraseña emitida. Pedí a Administración que use «Emitir clave» antes de iniciar sesión.",
        )

    now = datetime.now(timezone.utc)
    locked_until = _parse_utc(credential.get("locked_until"))
    if locked_until and locked_until > now:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Acceso temporalmente bloqueado. Intentá más tarde.")

    password_expiry = _parse_utc(credential.get("expires_at"))
    valid = (
        email == (credential.get("admin_email") or "").strip().lower()
        and (password_expiry is None or password_expiry > now)
        and _password_matches(payload.password, credential["password_salt"], credential["password_hash"])
    )
    if not valid:
        failed_attempts = int(credential.get("failed_attempts") or 0) + 1
        update: dict[str, Any] = {
            "failed_attempts": failed_attempts,
            "updated_at": now.isoformat(),
        }
        if failed_attempts >= 5:
            update["locked_until"] = (now + timedelta(minutes=15)).isoformat()
        try:
            supabase.table("store_access_credentials").update(update).eq("store_id", store_id).execute()
        except Exception as error:
            raise _error_db(error)
        if failed_attempts >= 5:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Demasiados intentos. Acceso bloqueado por 15 minutos.")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Correo o contraseña incorrectos.")

    if credential.get("must_change_password"):
        if credential.get("temporary_password_used_at"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="La contraseña temporal ya fue utilizada. Pedí a Administración que emita otra.",
            )
        change_token = secrets.token_urlsafe(32)
        change_expires_at = now + timedelta(minutes=15)
        if password_expiry:
            change_expires_at = min(change_expires_at, password_expiry)
        try:
            result = supabase.table("store_access_credentials").update(
                {
                    "failed_attempts": 0,
                    "locked_until": None,
                    "temporary_password_used_at": now.isoformat(),
                    "password_change_token_hash": hashlib.sha256(change_token.encode()).hexdigest(),
                    "password_change_expires_at": change_expires_at.isoformat(),
                    "updated_at": now.isoformat(),
                }
            ).eq("store_id", store_id).is_("temporary_password_used_at", "null").select("store_id").execute()
            if not result.data:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="La contraseña temporal ya fue utilizada. Pedí a Administración que emita otra.",
                )
        except Exception as error:
            raise _error_db(error)
        return {
            "success": True,
            "data": {
                "must_change_password": True,
                "change_token": change_token,
                "expires_at": change_expires_at.isoformat(),
            },
        }

    session_token = secrets.token_urlsafe(48)
    session_expires_at = now + timedelta(hours=12)
    try:
        supabase.table("store_access_sessions").insert(
            {
                "store_id": store_id,
                "admin_email": email,
                "token_hash": hashlib.sha256(session_token.encode()).hexdigest(),
                "expires_at": session_expires_at.isoformat(),
            }
        ).execute()
    except Exception as error:
        raise _error_db(error)
    return {
        "success": True,
        "data": {
            "must_change_password": False,
            "store_access_token": session_token,
            "store_id": store_id,
            "expires_at": session_expires_at.isoformat(),
        },
    }


@router.post("/{store_id}/access/change-password")
def cambiar_clave_comercio(store_id: str, payload: StoreAccessPasswordChangeDTO):
    _tienda(store_id, require_enabled=False)
    supabase = get_supabase_admin_client()
    change_hash = hashlib.sha256(payload.change_token.encode()).hexdigest()
    now = datetime.now(timezone.utc)
    try:
        result = (
            supabase.table("store_access_credentials").select("*")
            .eq("store_id", store_id)
            .eq("password_change_token_hash", change_hash)
            .maybe_single().execute()
        )
    except Exception as error:
        raise _error_db(error)
    credential = result.data
    change_expiry = _parse_utc(credential.get("password_change_expires_at")) if credential else None
    if not credential or not credential.get("must_change_password") or not change_expiry or change_expiry <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La solicitud de cambio venció. Volvé a ingresar.")
    if _password_matches(payload.new_password, credential["password_salt"], credential["password_hash"]):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La nueva contraseña debe ser distinta de la temporal.")

    salt, password_hash = _hash_password(payload.new_password)
    try:
        result = (
            supabase.table("store_access_credentials").update(
                {
                    "password_salt": salt,
                    "password_hash": password_hash,
                    "must_change_password": False,
                    "expires_at": None,
                    "failed_attempts": 0,
                    "locked_until": None,
                    "password_change_token_hash": None,
                    "password_change_expires_at": None,
                    "updated_at": now.isoformat(),
                }
            )
            .eq("store_id", store_id)
            .eq("password_change_token_hash", change_hash)
            .select("admin_email").execute()
        )
        if not result.data:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La solicitud de cambio ya fue utilizada.")
        email = result.data[0]["admin_email"]
        session_token = secrets.token_urlsafe(48)
        session_expires_at = now + timedelta(hours=12)
        supabase.table("store_access_sessions").insert(
            {
                "store_id": store_id,
                "admin_email": email,
                "token_hash": hashlib.sha256(session_token.encode()).hexdigest(),
                "expires_at": session_expires_at.isoformat(),
            }
        ).execute()
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)
    return {
        "success": True,
        "data": {
            "store_access_token": session_token,
            "store_id": store_id,
            "expires_at": session_expires_at.isoformat(),
        },
    }


@router.get("/{store_id}/access/session")
def validar_acceso_comercio(store_id: str, x_store_access_token: str | None = Header(default=None)):
    _tienda(store_id, require_enabled=False)
    if not x_store_access_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La sesión del comercio venció. Volvé a ingresar.")
    token_hash = hashlib.sha256(x_store_access_token.encode()).hexdigest()
    try:
        result = (
            get_supabase_admin_client().table("store_access_sessions")
            .select("store_id, admin_email, expires_at, revoked_at")
            .eq("store_id", store_id)
            .eq("token_hash", token_hash)
            .maybe_single().execute()
        )
    except Exception as error:
        raise _error_db(error)
    session = result.data
    expires_at = _parse_utc(session.get("expires_at")) if session else None
    if not session or session.get("revoked_at") or not expires_at or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La sesión del comercio venció. Volvé a ingresar.")
    return {
        "success": True,
        "data": {
            "store_id": session["store_id"],
            "admin_email": session["admin_email"],
            "expires_at": session["expires_at"],
        },
    }


@router.get("/{store_id}/inventory")
def listar_stock(store_id: str):
    _tienda(store_id)
    try:
        result = (
            get_supabase_admin_client().table("vendor_inventory").select("*")
            .eq("store_id", store_id).order("updated_at", desc=True).execute()
        )
        return {"success": True, "data": result.data or []}
    except Exception as error:
        raise _error_db(error)


@router.patch("/{store_id}/inventory/auto-save")
def actualizar_auto_guardado(store_id: str, payload: AutoSaveDTO):
    _tienda(store_id)
    try:
        result = (
            get_supabase_admin_client().table("stores")
            .update({"inventory_auto_save": payload.enabled})
            .eq("id", store_id).select("id").execute()
        )
        if not result.data:
            raise HTTPException(status_code=404, detail="No existe esa tienda.")
        return {"success": True, "data": {"inventory_auto_save": payload.enabled}}
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)


@router.post("/{store_id}/inventory")
def crear_articulo(store_id: str, payload: InventoryItemDTO):
    _tienda(store_id)
    data = payload.model_dump()
    data.update({"store_id": store_id, "is_active": payload.quantity > 0})
    try:
        result = get_supabase_admin_client().table("vendor_inventory").insert(data).select("*").execute()
        return {"success": True, "data": result.data[0]}
    except Exception as error:
        raise _error_db(error)


@router.put("/{store_id}/inventory/{item_id}")
def actualizar_articulo(store_id: str, item_id: str, payload: InventoryItemDTO):
    _tienda(store_id)
    data = payload.model_dump()
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    if payload.quantity == 0:
        data["is_active"] = False
    try:
        result = (
            get_supabase_admin_client().table("vendor_inventory").update(data)
            .eq("store_id", store_id).eq("id", item_id).select("*").execute()
        )
        if not result.data:
            raise HTTPException(status_code=404, detail="No existe ese repuesto en esta tienda.")
        return {"success": True, "data": result.data[0]}
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)


@router.patch("/{store_id}/inventory/{item_id}/status")
def actualizar_estado(store_id: str, item_id: str, is_active: bool):
    _tienda(store_id)
    try:
        result = (
            get_supabase_admin_client().table("vendor_inventory")
            .update({"is_active": is_active, "updated_at": datetime.now(timezone.utc).isoformat()})
            .eq("store_id", store_id).eq("id", item_id).select("*").execute()
        )
        if not result.data:
            raise HTTPException(status_code=404, detail="No existe ese repuesto en esta tienda.")
        return {"success": True, "data": result.data[0]}
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)


@router.delete("/{store_id}/inventory/{item_id}")
def borrar_articulo(store_id: str, item_id: str):
    _tienda(store_id)
    try:
        result = (
            get_supabase_admin_client().table("vendor_inventory").delete()
            .eq("store_id", store_id).eq("id", item_id).select("id").execute()
        )
        if not result.data:
            raise HTTPException(status_code=404, detail="No existe ese repuesto en esta tienda.")
        return {"success": True, "data": {"deleted": True}}
    except HTTPException:
        raise
    except Exception as error:
        raise _error_db(error)


@router.post("/{store_id}/inventory/import")
def importar_articulos(store_id: str, payload: list[InventoryItemDTO]):
    _tienda(store_id)
    if not payload or len(payload) > 500:
        raise HTTPException(status_code=422, detail="Importá entre 1 y 500 repuestos por archivo.")
    rows = []
    for item in payload:
        row = item.model_dump()
        row.update({"store_id": store_id, "is_active": item.quantity > 0})
        rows.append(row)
    try:
        result = get_supabase_admin_client().table("vendor_inventory").insert(rows).select("*").execute()
        return {"success": True, "data": result.data or []}
    except Exception as error:
        raise _error_db(error)
