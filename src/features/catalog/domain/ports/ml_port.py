from abc import ABC, abstractmethod
from typing import List, Optional


class IMercadoLibreClient(ABC):

    @abstractmethod
    async def search_products(self, query: str, vehicle_context: dict,
                              limit: int = 5) -> List[dict]:
        """GET /users/{owner}/items/search + GET /items?ids=... (catálogo PROPIO).
        Devuelve lista de items con {title, image_url, oem, price, currency, permalink, stock}.
        Ante cualquier error -> lista vacía (nunca propaga excepción a la búsqueda)."""
        ...

    @abstractmethod
    async def extract_oem_numbers(self, items: List[dict]) -> List[str]:
        """Extrae números OEM (PART_NUMBER) de products ML."""
        ...
