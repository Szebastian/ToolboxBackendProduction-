"""Endpoint nuevo. El buscador existente `/catalog/search` queda intacto."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from src.features.catalog.application.use_cases.hybrid_search_use_case import HybridSearchUseCase
from src.features.catalog.infrastructure.adapters.local_vin_decoder import LocalVinDecoder
from src.features.catalog.infrastructure.adapters.ml_products_adapter import MLProductsAdapter
from src.features.catalog.infrastructure.adapters.supabase_catalog_search import SupabaseCatalogSearch
from src.features.catalog.infrastructure.routers.catalog_router import get_external_catalog
from src.features.smart_search.application.dtos.smart_search_dtos import SmartSearchInput
from src.features.smart_search.application.use_cases.smart_search_use_case import SmartSearchUseCase
from src.features.smart_search.infrastructure.adapters.search_history_repository import SearchHistoryRepository
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
from src.shared_kernel.infrastructure.security.rate_limit import limitar

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/catalog", tags=["Smart Search"]
)


@router.get("/smart-search")
async def smart_search(
    request: Request,
    q: str = Query(..., min_length=1),
    vin: str | None = Query(default=None),
    engine_number: str | None = Query(default=None),
    position: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    model: str | None = Query(default=None),
    user_type: str = Query(default="buyer", pattern="^(buyer|mechanic)$"),
    limit: int = Query(default=20, ge=1, le=50),
):
    """Motor de reglas sobre el buscador existente.

    Rate limit: 60 consultas/hora por IP (cada llamada puede consultar
    hasta 3 variantes, contra las 120 del buscador clásico).
    """
    limitar(request, 60)
    try:
        supabase = get_supabase_admin_client()
        hibrido = HybridSearchUseCase(
            decoder=LocalVinDecoder(),
            catalog_search=SupabaseCatalogSearch(supabase),
            ml=MLProductsAdapter(supabase),
            cache=supabase,
            external=get_external_catalog(),
        )
        caso = SmartSearchUseCase(
            hybrid=hibrido,
            history=SearchHistoryRepository(supabase),
        )
        res = await caso.execute(SmartSearchInput(
            query=q,
            vin=vin,
            engine_number=engine_number,
            position=position,
            brand=brand,
            model=model,
            user_type=user_type,
            limit=limit,
        ))
        return {
            "success": True,
            "data": {
                "query": res.query,
                "total": res.total,
                "vehicle": res.vehicle,
                "analysis": res.analysis.to_dict() if res.analysis else None,
                "confidence": res.confidence.to_dict() if res.confidence else None,
                "ai": res.ai.to_dict() if res.ai else None,
                "results": [
                    {
                        "title": r.title,
                        "source": r.source,
                        "image_url": r.image_url,
                        "oem": r.oem,
                        "price": r.price,
                        "currency": r.currency,
                        "compatible": r.compatible,
                        "catalog_part_id": r.catalog_part_id,
                        "permalink": r.permalink,
                        "stock": r.stock,
                        "match_level": r.match_level,
                        "match_reasons": list(r.match_reasons),
                        "query_variant": r.query_variant,
                    }
                    for r in res.results
                ],
            },
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
