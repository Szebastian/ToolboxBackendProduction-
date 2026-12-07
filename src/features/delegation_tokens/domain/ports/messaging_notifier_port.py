from abc import ABC, abstractmethod


class IMessagingNotifier(ABC):
    """Notificación interna de Toolbox.

    Regla de negocio: cero WhatsApp. El aviso queda dentro del panel y el
    enlace de acceso se comparte desde ahí; nunca se envía por un canal externo.
    """

    @abstractmethod
    async def notify_delegation_ready(
        self,
        mechanic_name: str,
        direct_url: str,
        parts_request_id: str,
        token_id: str,
        expires_at: str,
    ) -> None:
        pass
