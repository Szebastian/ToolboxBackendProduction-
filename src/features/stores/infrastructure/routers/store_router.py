"""Datos de transferencia bancaria de una tienda (titular / alias / CBU).

Los carga el vendedor desde Liquidaciones y los usa el administrador para
transferirle el neto y comprarle los repuestos. Se guarda con service_role
(bypasea RLS) y el endpoint valida que quien escribe sea el dueño de la
tienda (o un admin). En modo demo (EXIGIR_JWT=false sin token) se permite,
igual que el resto de los routers.
"""
import re
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/stores", tags=["Stores"]
)

CAMPOS = ("bank_holder", "bank_alias", "bank_cbu", "bank_updated_at")


class BankDataDTO(BaseModel):
    holder: str = Field(default="", max_length=120)
    alias: str = Field(default="", max_length=64)
    cbu: str = Field(default="", max_length=34)


def _perfil_role(supabase, user_id: str) -> str:
    perfil = (
        supabase.table("profiles").select("role").eq("id", user_id).maybe_single().execute()
    )
    if perfil is None or not perfil.data:
        return ""
    return (perfil.data.get("role") or "").strip().lower()


@router.put("/{store_id}/bank-data")
def guardar_datos_transferencia(
    store_id: str, payload: BankDataDTO, user: dict = Depends(usuario_actual)
) -> Dict[str, Any]:
    cbu = re.sub(r"[\s-]", "", payload.cbu or "")
    if cbu and (not cbu.isdigit() or len(cbu) != 22):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="El CBU debe tener exactamente 22 dígitos.",
        )

    alias = (payload.alias or "").strip()
    if alias and not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", alias):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="El alias solo puede llevar letras, números, punto, guion bajo y guion (3 a 64 caracteres).",
        )

    holder = (payload.holder or "").strip()
    if not holder and not alias and not cbu:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cargá al menos el titular o la cuenta (alias / CBU).",
        )

    supabase = get_supabase_admin_client()

    consulta = supabase.table("stores").select("id, owner_id, name").eq("id", store_id)
    # maybe_single revienta si la fila no existe; se maneja a mano.
    try:
        res = consulta.maybe_single().execute()
    except Exception:
        res = None
    tienda = res.data if res is not None and res.data else None
    if not tienda:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No existe esa tienda."
        )

    # Dueño del mostrador (o admin). Sin usuario (demo anónimo) se permite.
    uid = user.get("id") if user else None
    if uid:
        rol = _perfil_role(supabase, uid)
        if rol != "admin" and tienda.get("owner_id") != uid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo el dueño de la tienda puede editar sus datos de transferencia.",
            )

    cambios: Dict[str, Any] = {
        "bank_holder": holder or None,
        "bank_alias": alias or None,
        "bank_cbu": cbu or None,
        "bank_updated_at": datetime.now(timezone.utc).isoformat(),
    }

    try:
        actualizada = (
            supabase.table("stores")
            .update(cambios)
            .eq("id", store_id)
            .execute()
        )
    except Exception as e:
        texto = str(e)
        if "PGRST204" in texto or "bank_" in texto:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Falta la migración 12 en Supabase: corré 12_datos_transferencia_tienda.sql en el SQL Editor y volvé a guardar.",
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"No pude guardar los datos de transferencia: {texto}",
        )

    fila = None
    if actualizada is not None and actualizada.data:
        fila = actualizada.data[0]
    if not fila:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se actualizó ninguna fila (¿corriste la migración 12?).",
        )

    return {
        "success": True,
        "data": {
            "id": fila.get("id"),
            "name": fila.get("name"),
            "bank_holder": fila.get("bank_holder"),
            "bank_alias": fila.get("bank_alias"),
            "bank_cbu": fila.get("bank_cbu"),
            "bank_updated_at": fila.get("bank_updated_at"),
        },
    }
