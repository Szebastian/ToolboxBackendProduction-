from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from src.features.mechanics.domain.mechanic import Mechanic
from src.features.mechanics.domain.ports.mechanic_repository_port import IMechanicRepository
import asyncio


class SupabaseMechanicRepository(IMechanicRepository):
    """Gestiona mecánicos habilitados, permisos por vehículo y altas por tarjeta verde."""

    def __init__(self, supabase_client):
        self.supabase = supabase_client

    async def list_enabled(self, limit: int = 50) -> list[Mechanic]:
        response = (
            await asyncio.to_thread(self.supabase.table("profiles")
            .select("id, full_name, business_name, phone, city")
            .eq("role", "mechanic")
            .order("full_name")
            .limit(limit).execute)
        )
        return [
            Mechanic(
                id=row["id"],
                full_name=row.get("full_name") or "",
                business_name=row.get("business_name"),
                phone=row.get("phone"),
                city=row.get("city"),
            )
            for row in (response.data or [])
        ]

    async def create_mechanic_account(
        self,
        email: str,
        password: str,
        full_name: str,
        business_name: Optional[str],
        phone: Optional[str],
        city: Optional[str],
    ) -> dict:
        """Alta directa de mecánico por Administración (sin diagnósticos ni puntos)."""
        created = self.supabase.auth.admin.create_user({
            "email": email,
            "password": password,
            "email_confirm": True,
            "user_metadata": {
                "full_name": full_name,
                "business_name": business_name,
                "role": "mechanic",
            },
        })
        uid = created.user.id
        profile_row = {
            "id": uid,
            "email": email,
            "full_name": full_name,
            "business_name": business_name,
            "phone": phone,
            "role": "mechanic",
        }
        if city:
            profile_row["city"] = city
        try:
            await asyncio.to_thread(self.supabase.table("profiles").upsert(profile_row).execute)
        except Exception:
            profile_row.pop("city", None)
            await asyncio.to_thread(self.supabase.table("profiles").upsert(profile_row).execute)
        return profile_row

    async def grant_authorization(
        self,
        vehicle_id: str,
        owner_id: str,
        mechanic_id: str,
        expires_at: str,
    ) -> dict:
        row = {
            "id": str(uuid4()),
            "vehicle_id": vehicle_id,
            "owner_id": owner_id,
            "mechanic_id": mechanic_id,
            "status": "active",
            "expires_at": expires_at,
        }
        res = await asyncio.to_thread(self.supabase.table("mechanic_authorizations").insert(row).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar el permiso temporal del mecánico.")
        return res.data[0]

    async def revoke_authorization(self, auth_id: str, owner_id: Optional[str] = None) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        query = (
            self.supabase.table("mechanic_authorizations")
            .update({"status": "revoked", "revoked_at": now})
            .eq("id", auth_id)
        )
        if owner_id:
            query = query.eq("owner_id", owner_id)
        res = await asyncio.to_thread(query.execute)
        if not res or not res.data:
            raise ValueError("Permiso no encontrado o sin autorización para revocarlo.")
        return res.data[0]

    async def list_authorizations(
        self,
        owner_id: Optional[str] = None,
        mechanic_id: Optional[str] = None,
        vehicle_id: Optional[str] = None,
    ) -> list[dict]:
        query = self.supabase.table("mechanic_authorizations").select("*").order("created_at", desc=True)
        if owner_id:
            query = query.eq("owner_id", owner_id)
        if mechanic_id:
            query = query.eq("mechanic_id", mechanic_id)
        if vehicle_id:
            query = query.eq("vehicle_id", vehicle_id)
        res = await asyncio.to_thread(query.execute)
        return res.data or []

    async def create_temporary_client_vehicle(self, payload: dict) -> dict:
        """Alta temporal por tarjeta verde para adulto mayor / cliente sin cuenta."""
        temp_email = f"temp.{uuid4().hex[:10]}@clientes.toolbox.local"
        created = self.supabase.auth.admin.create_user({
            "email": temp_email,
            "password": uuid4().hex + "Aa1!",
            "email_confirm": True,
            "user_metadata": {
                "full_name": payload["owner_name"],
                "is_temporary": True,
            },
        })
        owner_id = created.user.id
        profile_row = {
            "id": owner_id,
            "email": temp_email,
            "full_name": payload["owner_name"],
            "phone": payload.get("owner_phone"),
            "role": "customer",
            "city": payload.get("city"),
            "is_temporary": True,
            "created_by_mechanic_id": payload["mechanic_id"],
        }
        await asyncio.to_thread(self.supabase.table("profiles").upsert(profile_row).execute)

        vehicle_row = {
            "id": str(uuid4()),
            "owner_id": owner_id,
            "license_plate": payload["license_plate"].upper().strip(),
            "vin": payload.get("vin"),
            "brand": payload["brand"],
            "model": payload["model"],
            "year": payload["year"],
            "engine_details": payload.get("engine_details"),
            "green_card_url": payload.get("green_card_url"),
        }
        v_res = await asyncio.to_thread(self.supabase.table("vehicles").insert(vehicle_row).execute)
        if not v_res or not v_res.data:
            raise Exception("No se pudo registrar el vehículo temporal.")

        auth_row = await self.grant_authorization(
            vehicle_id=v_res.data[0]["id"],
            owner_id=owner_id,
            mechanic_id=payload["mechanic_id"],
            expires_at=payload["expires_at"],
        )
        return {
            "owner": profile_row,
            "vehicle": v_res.data[0],
            "authorization": auth_row,
        }
