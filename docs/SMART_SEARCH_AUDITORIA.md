# Auditoría del sistema existente (previo al cambio)

Fecha: 2026-11-20. Alcance: `toolbox-backend` y `toolbox-frontend`. Solo lectura; no se borró ni reemplazó ninguna funcionalidad.

## 1. Buscador actual

| Capa | Ubicación | Qué hace |
|---|---|---|
| Router | `src/features/catalog/infrastructure/routers/catalog_router.py` | `GET /api/v1/catalog/search` (q, vin, engine_number, position, limit). Rate limit 120/h por IP. |
| Caso de uso | `src/features/catalog/application/use_cases/hybrid_search_use_case.py` | Decodifica VIN (best-effort), consulta catálogo propio + Mercado Libre + catálogos externos opcionales y concatena. |
| DTOs | `src/features/catalog/application/dtos/catalog_dtos.py` | `SearchQuery`, `SearchResultItem`, `SearchResponse` (dataclasses frozen). |
| Adaptadores | `src/features/catalog/infrastructure/adapters/` | `SupabaseCatalogSearch`, `MLProductsAdapter`, `TiendanubeStorefrontAdapter`, `WooCommerceStoreApiAdapter`, `ExternalCatalogAggregator`. |
| Frontend | `src/app/buscar/buscar.component.ts` + `src/application/services/catalogo-repuestos.angular.service.ts` | Busca, filtra compatibilidad con el auto activo y amplía con el catálogo real solo cuando hay 0 coincidencias. |

Hallazgos relevantes:

- `position` y `vehicle_id` se aceptan pero no se usan en el caso de uso.
- El docstring anuncia ranking por precio/MEL/popularidad que **no está implementado**: los resultados se concatenan.
- La compatibilidad se calcula en memoria a partir de la familia del motor (`nafta`/`diesel` ⇒ `yes`, si no `unknown`). No hay tabla de compatibilidad por pieza.
- Los sinónimos existían hardcodeados en tres adapters (`parrilla`/`rejilla`), sin servicio ni configuración.

## 2. Tablas (inferidas del código; no hay `.sql` en el backend)

Existen y se usan: `part_categories`, `part_subcategories`, `catalog_parts`, `catalog_part_photos`, `oem_part_numbers`, `ml_query_cache`, `vehicle_cache`, `parts_requests`, `parts_request_items`, `vendor_quotes`, `orders`, `order_items`, `vehicles`, `profiles`, `delegation_tokens`, más `auth.users` y el bucket `part-photos`.

De las 11 tablas pedidas en el requerimiento:

| Solicitada | Estado real |
|---|---|
| `part_categories` | Existe |
| `parts` | Falta; equivalente funcional: `catalog_parts` |
| `part_synonyms` | Falta (sinónimos en código) |
| `part_brands` | Falta (marca es columna suelta) |
| `part_codes` | Falta; equivalente: `oem_part_numbers` |
| `part_equivalences` | Falta |
| `vehicle_part_compatibility` | Falta (flag calculado en memoria) |
| `part_images` | Falta como tabla; equivalente: `catalog_part_photos` + bucket |
| `image_part_matches` | Falta |
| `search_history` | Falta (aproximaciones: `vehicle_cache`, `ml_query_cache`) |
| `search_analysis` | Falta |

## 3. OpenRouter y cachés

- OpenRouter se usa **solo** en `cedula_extraccion` (OCR de cédula): olas de modelos free, `MAX_TOKENS=1500`, `TIMEOUT_SEG=60`, `GRACE_SEG=22`, caché en memoria 15 min, sin logging de tokens/costo.
- No existía integración de IA con la búsqueda.
- Cachés: OpenRouter cédula (memoria), Tiendanube y WooCommerce (memoria, TTL 300 s), Mercado Libre (tabla `ml_query_cache`, TTL 3 días), VIN (`vehicle_cache`), fotos subidas (bucket `part-photos`, sin deduplicación).

## 4. Frontend

- `/buscar` usa directamente `CatalogoRepuestosService` + `DemoApiService`; la capa hexagonal (`BuscarRepuestosUseCase`, `CatalogoRepuestosPort`) existe pero no está cableada al buscador.
- "Buscar yo" / "Enviar a mi mecánico" viven en `home.component.html`, no en `/buscar`.
- `POST /parts-requests/` solo se llama hoy desde `HomeComponent.delegarA(m)`.
- Fotos del comprador: `data URL`/`ObjectURL` en memoria; el único upload real es `POST /uploads/photo` desde el panel repuestero.
- No había resumen confirmable antes de crear la solicitud, ni estilo typeform en `/buscar`.
- Tests: solo `app.spec.ts` (2 pruebas del shell) con Vitest.

## 5. Conclusión

El buscador funcionaba con fuentes reales, pero no tenía normalización, sinónimos configurables, categorías en el motor, evaluación de confianza ni respaldo de IA. La evolución se hizo **sumando** un endpoint y servicios nuevos, sin modificar el contrato de `/catalog/search`.
