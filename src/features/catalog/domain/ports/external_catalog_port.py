from abc import ABC, abstractmethod
from typing import List


class IExternalCatalog(ABC):
    """Fuente externa pública de catálogo real (catálogo libre).

    Contrato mínimo para que el buscador híbrido pueda sumar productos de un
    catálogo de terceros sin conocer al proveedor. Toda implementación debe ser
    tolerante a fallos: ante error de red devuelve lista vacía.
    """

    @abstractmethod
    async def search_products(self, query: str, vehicle_context: dict,
                              limit: int = 20) -> List[dict]:
        """Devuelve items con {title, image_url, oem, price, currency, permalink, stock}."""
        ...
