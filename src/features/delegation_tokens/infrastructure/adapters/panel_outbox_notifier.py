from datetime import datetime, timezone
from typing import Optional
from supabase import Client

from ...domain.ports.messaging_notifier_port import IMessagingNotifier
import asyncio


class PanelOutboxNotifier(IMessagingNotifier):
    """Notificación in-app: deja el aviso en `event_outbox`.

    No envía nada por WhatsApp ni por ningún canal externo: el panel lo lee y
    muestra el enlace de delegación para compartirlo desde adentro.
    """

    def __init__(self, supabase: Client):
        self.supabase = supabase

    async def notify_delegation_ready(
        self,
        mechanic_name: str,
        direct_url: str,
        parts_request_id: str,
        token_id: str,
        expires_at: str,
    ) -> None:
        try:
            await asyncio.to_thread(self.supabase.table("event_outbox").insert({
                "topic": "delegation.link_created",
                "payload": {
                    "channel": "panel",
                    "mechanicName": mechanic_name,
                    "accessUrl": direct_url,
                    "partsRequestId": parts_request_id,
                    "tokenId": token_id,
                    "expiresAt": expires_at,
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                },
                "idempotency_key": f"delegation:{token_id}",
            }).execute)
        except Exception as exc:
            # El outbox es best-effort: la delegación ya quedó creada y el
            # enlace se devuelve igual en la respuesta del panel.
            print(f"[PanelNotifier] No se pudo registrar el aviso: {exc}")
