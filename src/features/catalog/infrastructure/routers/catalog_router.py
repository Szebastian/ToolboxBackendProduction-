import re

from fastapi import Depends, APIRouter, HTTPException, status, Query, Request
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
from src.shared_kernel.infrastructure.security.rate_limit import limitar
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.features.catalog.infrastructure.adapters.supabase_catalog_repository import SupabaseCatalogRepository
from src.features.catalog.infrastructure.adapters.supabase_taxonomy_repository import SupabaseTaxonomyRepository
from src.features.catalog.infrastructure.adapters.supabase_catalog_search import SupabaseCatalogSearch
from src.features.catalog.infrastructure.adapters.ml_products_adapter import MLProductsAdapter
from src.features.catalog.infrastructure.adapters.vehicle_cache_adapter import VehicleCacheAdapter
from src.features.catalog.infrastructure.adapters.local_vin_decoder import LocalVinDecoder
from src.features.catalog.infrastructure.adapters.nhtsa_vin_lookup import NhtsaVinLookup
from src.features.catalog.infrastructure.adapters.tiendanube_storefront_adapter import TiendanubeStorefrontAdapter
from src.features.catalog.infrastructure.adapters.woocommerce_store_api_adapter import WooCommerceStoreApiAdapter
from src.features.catalog.infrastructure.adapters.external_catalog_aggregator import ExternalCatalogAggregator
from src.features.catalog.domain.ports.external_catalog_port import IExternalCatalog
from src.features.catalog.application.dtos.catalog_dtos import DecodeVehicleInput, SearchQuery, SearchVehicleContext
from src.features.catalog.application.use_cases.decode_vehicle_use_case import DecodeVehicleUseCase
from src.features.catalog.application.use_cases.get_taxonomy_use_case import GetTaxonomyUseCase
from src.features.catalog.application.use_cases.hybrid_search_use_case import HybridSearchUseCase

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/catalog", tags=["Catalog"])


def get_catalog_repo() -> SupabaseCatalogRepository:
    supabase = get_supabase_admin_client()
    return SupabaseCatalogRepository(supabase)


def get_external_catalog() -> IExternalCatalog | None:
    """Catálogos libres habilitados (Tiendanube y/o WooCommerce).

    Cada adapter se activa solo con su flag en .env y una tienda configurada.
    Si ninguno está activo devolvemos None y la búsqueda sigue igual.
    """
    adapters = []
    tiendanube = TiendanubeStorefrontAdapter()
    if tiendanube.enabled:
        adapters.append(tiendanube)
    woocommerce = WooCommerceStoreApiAdapter()
    if woocommerce.enabled:
        adapters.append(woocommerce)
    return ExternalCatalogAggregator(adapters) if adapters else None


@router.get("/")
async def search_catalog(q: str = "", limit: int = 50):
    """Busca repuestos del catálogo (alimentado por las fotos de los vendedores)."""
    try:
        repo = get_catalog_repo()
        parts = await repo.search(q, limit)
        return {"success": True, "data": parts}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/taxonomy")
async def get_taxonomy(engine_family: str | None = Query(default=None, description="nafta | diesel | turbo | aspirado")):
    """Árbol de las 14 categorías + subcategorías filtradas por motorización."""
    try:
        supabase = get_supabase_admin_client()
        uc = GetTaxonomyUseCase(SupabaseTaxonomyRepository(supabase))
        tree = await uc.execute(engine_family)
        return {"success": True, "data": tree}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/decode")
async def decode_vehicle(vin: str = Query(..., min_length=1),
                         engine_number: str | None = Query(default=None)):
    """Decodifica VIN Mercosur (+ motor) — cache-first en vehicle_cache."""
    try:
        supabase = get_supabase_admin_client()
        decoder = LocalVinDecoder()
        uc = DecodeVehicleUseCase(decoder, VehicleCacheAdapter(supabase))
        spec = await uc.execute(DecodeVehicleInput(vin=vin, engine_number=engine_number))
        return {"success": True, "data": spec}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/vin")
async def lookup_vin(request: Request,
                     vin: str = Query(..., min_length=1),
                     engine_number: str | None = Query(default=None)):
    """VIN -> vehículo. Local (WMI Mercosur) + VPIC/NHTSA cuando está disponible.

    Rate limit: 60 consultas/hora por IP.
    """
    limitar(request, 60)
    clean = re.sub(r'[^A-Z0-9]', '', (vin or '').upper())
    if len(clean) != 17:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="El VIN debe tener 17 caracteres alfanuméricos.")
    try:
        data = await NhtsaVinLookup().lookup(clean, engine_number)
        return {"success": True, "data": data}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/search")
async def hybrid_search(request: Request,
                        q: str = Query(..., min_length=1),
                        vin: str | None = Query(default=None),
                        engine_number: str | None = Query(default=None),
                        position: str | None = Query(default=None),
                        limit: int = Query(default=20, ge=1, le=50)):
    """Búsqueda híbrida: catálogo vendedor + Mercado Libre.

    Rate limit: 120 consultas/hora por IP.
    """
    limitar(request, 120)
    try:
        supabase = get_supabase_admin_client()
        uc = HybridSearchUseCase(
            decoder=LocalVinDecoder(),
            catalog_search=SupabaseCatalogSearch(supabase),
            ml=MLProductsAdapter(supabase),
            cache=supabase,
            external=get_external_catalog(),
        )
        ctx = SearchVehicleContext(vin=vin, engine_number=engine_number, position=position)
        res = await uc.execute(SearchQuery(query=q, ctx=ctx, limit=limit))
        return {
            "success": True,
            "data": {
                "query": res.query,
                "total": res.total,
                "vehicle": res.vehicle,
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
                    } for r in res.results
                ],
            },
        }
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
