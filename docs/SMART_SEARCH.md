# Motor de reglas inteligente — Toolbox Patagonia

Entrega incremental sobre el buscador existente. Prioridad: **1) catálogo y reglas, 2) búsqueda aproximada, 3) IA como respaldo**.

## 1. Qué cambió (y qué no)

**No se reemplaza nada.** `GET /api/v1/catalog/search` sigue igual. Se agrega:

- `GET /api/v1/catalog/smart-search` (backend)
- `DemoApiService.buscarInteligente()` y un fallback automático al buscador clásico (frontend)
- Interpretación visible en `/buscar` (estilo typeform), chips de corrección, resumen confirmable antes de crear la solicitud y delegación al mecánico

Si el endpoint nuevo no existe, falla o se cae por rate limit, el frontend sigue mostrando exactamente los mismos resultados de siempre.

## 2. Arquitectura

```
src/features/smart_search/
├── application/
│   ├── dtos/smart_search_dtos.py
│   ├── services/
│   │   ├── text_normalization_service.py          Etapa 2
│   │   ├── synonym_service.py                     Etapa 3
│   │   ├── category_classification_service.py     Etapa 4
│   │   ├── vehicle_context_service.py             Etapas 1/6 (reutiliza LocalVinDecoder)
│   │   ├── compatibility_service.py               Etapa 6 (no infiere compatibilidad)
│   │   ├── confidence_evaluator_service.py        Etapa 6
│   │   ├── rule_engine_service.py                 Orquestador de reglas
│   │   └── ai_model_router_service.py             Etapa 7 (condicional)
│   └── use_cases/smart_search_use_case.py
└── infrastructure/
    ├── adapters/
    │   ├── openrouter_client.py
    │   ├── image_analysis_service.py              Punto de extensión (apagado)
    │   └── search_history_repository.py           Opcional
    ├── data/{normalization,synonyms,categories}.json
    └── routers/smart_search_router.py
```

DI manual, igual que el resto del backend: las factories viven en el router. No se agregó ninguna librería npm al frontend; en backend solo `pytest` como dependencia de desarrollo (`requirements-dev.txt`).

## 3. Flujo del motor

```mermaid
flowchart TD
    A[Texto + vehículo activo/VIN + fotos opcionales + tipo de usuario] --> B{Texto vacío?}
    B -- sí --> Z[0 resultados, sin consultas]
    B -- no --> C[Normalización: minúsculas, acentos, abreviaturas, typos, cantidad, posición]
    C --> D[Diccionario de sinónimos configurable y consciente de categoría]
    D --> E[Clasificación en 14 categorías]
    E --> F[Variantes: original → normalizado → canónicos]
    F --> G[HybridSearchUseCase existente: Supabase + ML propio + tiendas configuradas]
    G --> H{Resultados suficientes en la 1ª variante?}
    H -- sí --> I[Deduplicar por URL/título+código]
    H -- no --> J[Probar hasta SMART_SEARCH_MAX_VARIANTS variantes]
    J --> I
    I --> K[Compatibilidad: solo respeta lo que la fuente informa]
    K --> L[Confianza cualitativa: exacta / probable / ambigua / sin resultados]
    L --> M{ ambigua o sin resultados e IA habilitada? }
    M -- sí --> N[OpenRouter: 1 intento, JSON estructurado, timeout y caché]
    M -- no --> O[Respuesta]
    N --> O
    O --> P[UI: interpretación, chips, resumen, solicitud]
```

### Reglas importantes

- **Input vacío ⇒ 0 resultados y 0 consultas** (se respeta la decisión previa del producto).
- Se consulta primero con el texto original. Si devuelve ≥3 resultados, no se consultan más variantes (control de DB/ML/costo).
- Un sinónimo **no demuestra compatibilidad**. La compatibilidad solo puede venir informada por la fuente (`yes`/`no`); `unknown` se muestra como "no verificada".
- **No se inventa un porcentaje de confianza**: no hay calibración sobre datos reales. Se usan estados cualitativos con razones auditables (`codigo_oem_coincidente`, `nombre_canonical_coincidente`, `termino_sinonimo_en_titulo`, etc.).
- Ninguna frase de IA afirma diagnóstico mecánico ni compatibilidad.
- No hay scraping: las fuentes siguen siendo Supabase, publicaciones propias de ML y Store APIs configuradas.

## 4. Endpoints

### `GET /api/v1/catalog/smart-search`

Parámetros: `q` (obligatorio), `vin`, `engine_number`, `position`, `brand`, `model`, `user_type= buyer|mechanic`, `limit` (1–50). Rate limit: 60/h por IP.

Respuesta `{ success, data }` con:

```jsonc
{
  "query": "balatas",
  "total": 1,
  "vehicle": { "...": "..." },
  "analysis": {
    "original": "balatas",
    "normalized": "balatas",
    "synonyms": [{ "term": "balatas", "canonical": "pastillas de freno", "category": "frenos", "reason": "termino_equivalente" }],
    "categories": [{ "slug": "frenos", "nombre": "Frenos", "motivo": "sinonimo_reconocido" }],
    "alternativeQueries": ["balatas", "pastillas de freno", "Frenos"],
    "isProblemDescription": false
  },
  "confidence": { "state": "exacta", "mensaje": "...", "perResult": [...] },
  "ai": null,
  "results": [{ "title": "...", "source": "mercado_libre", "match_level": "exacta", "match_reasons": [], "...": "..." }]
}
```

`GET /api/v1/catalog/search` queda sin cambios.

## 5. Diccionario y categorías

- `infrastructure/data/synonyms.json`: configurable, con `term`, `canonical`, `category`, `context` (`delantero`, `trasero`, `diesel`, …) y `enabled`. Incluye los ejemplos del requerimiento: balatas, bomba de nafta, bieletas, correa dentada, amortiguadores delanteros, filtro de aceite, parrilla/rejilla.
- `infrastructure/data/categories.json`: las 14 categorías del requerimiento con `keywords` y `problem_keywords`. Se pueden agregar categorías sin tocar código.
- `infrastructure/data/normalization.json`: abreviaturas, correcciones controladas, marcadores de problema, posiciones y unidades. El texto original nunca se sobrescribe.

## 6. Modelo de datos y migración

`migrations/001_smart_search.sql` se ejecuta **a mano en el SQL Editor de Supabase**. El backend no aplica DDL.

No se duplican tablas:

| Pedido | Uso real |
|---|---|
| `parts` | `catalog_parts` |
| `part_codes` | `oem_part_numbers` (+ `code_type`) |
| `part_images` | `catalog_part_photos` (+ `image_kind`) |
| `part_categories` | `part_categories` (ya existe) |

Se crean solo las que faltan: `part_synonyms`, `part_brands`, `part_equivalences`, `vehicle_part_compatibility`, `image_part_matches`, `search_history`, `search_analysis`. Todas con RLS y sin políticas públicas: el conocimiento validado lo escribe el backend con service_role.

El enriquecimiento progresivo respeta los estados `request`, `offer`, `catalog`, `pending_validation`. Nada se incorpora automáticamente como confirmado: `validated_by`/`validated_at` son obligatorios para pasar a catálogo.

**Estado actual:** la migración está entregada pero **no aplicada**; el historial de búsquedas queda apagado (`SMART_SEARCH_PERSIST_HISTORY=false`) hasta que se aplique.

## 7. Configuración

Variables nuevas (todas opcionales; valores por defecto seguros en `.env.example`):

| Variable | Default | Uso |
|---|---|---|
| `SMART_SEARCH_MAX_VARIANTS` | `3` | Máximo de variantes por búsqueda |
| `SMART_SEARCH_MIN_EXACT` | `1` | Coincidencias exactas para estado `exacta` |
| `SMART_SEARCH_AI_ENABLED` | `false` | Respaldo de IA |
| `SMART_SEARCH_AI_MODEL` | `OPENROUTER_FALLBACK_PAGO` | Modelo único, sin carrera de modelos |
| `SMART_SEARCH_AI_MAX_CALLS` | `20` | Tope de llamadas por proceso |
| `SMART_SEARCH_AI_CACHE_TTL` | `1800` | Caché en memoria por consulta |
| `SMART_SEARCH_PERSIST_HISTORY` | `false` | Requiere migración aplicada |
| `SMART_SEARCH_IMAGE_AI_ENABLED` | `false` | Análisis de fotos (no implementado aún) |

La IA usa `OPENROUTER_API_KEY` ya existente, `timeout=12 s`, `max_tokens=400`, `temperature=0`, un solo intento y JSON estricto. Si falla, la búsqueda termina igual y se devuelve `ai.motivo = "respaldo_de_ia_no_disponible"`. Consumo se registra en stdout (`smart_search_ai_ok` / `smart_search_ai_error`) sin claves ni datos sensibles.

## 8. Frontend

- `src/app/buscar/analisis-view.ts`: helper puro que convierte el análisis en chips (sin duplicados, sin repetir la consulta original) y arma la pregunta guiada.
- `src/application/services/demo-api.service.ts`: `buscarInteligente()`.
- `src/application/services/catalogo-repuestos.angular.service.ts`: intenta el endpoint nuevo y cae al clásico; expone `analisis` y `confianza`.
- `src/app/buscar/buscar.component.ts`: toggle comprador/mecánico (mismo motor), tarjeta de interpretación, chips accionables, botón "Elegir y pedir cotización", resumen antes de `POST /parts-requests/`, foto vía `/uploads/photo` y delegación vía `/delegations/delegate`.
- `src/styles.css`: estilos typeform (globales, para no exceder el presupuesto de CSS por componente). Targets táctiles ≥44 px y `env(safe-area-inset-bottom)`. El dock inferior queda idéntico al de `/` y `/cliente`.

## 9. Pruebas y verificación realizada

Backend:

```
python -m compileall src
.\venv\Scripts\python.exe -m pytest tests -q     # 9 passed
```

Frontend:

```
npm run build                                     # OK (warnings preexistentes)
npm test -- --watch=false                         # 5 passed
```

End-to-end (instancia temporal en :10001, luego apagada):

- `?q=balatas` → sinónimo `pastillas de freno`, estado `exacta`, 1 resultado real; UI muestra la interpretación y los chips.
- `?q=ruido al frenar` → categorías `frenos,suspension`, estado `ambigua`, pregunta guiada "Por lo que describiste, ¿estás buscando repuestos de frenos?" y aviso de que no es diagnóstico.
- Resumen: se abrió con pieza, auto, cantidad e interpretación; **no se envió ninguna solicitud** durante la prueba.
- `?q=balatas` contra el backend antiguo (:10000) → 404 del endpoint nuevo, fallback al buscador clásico sin errores de consola.

No se pudo emular un viewport de 390 px con la herramienta de navegador disponible (no expone cambio de viewport); la verificación visual se hizo al ancho de ventana disponible. Queda pendiente la comprobación visual a 390 px en el dispositivo/Herramientas de Desarrollo.

## 10. Límites conocidos / siguiente etapa

1. **Reiniciar el backend** para que el proceso activo en `:10000` cargue el nuevo router (corría sin `--reload`). Hasta entonces el frontend usa el fallback clásico.
2. Aplicar `migrations/001_smart_search.sql` y recién después activar `SMART_SEARCH_PERSIST_HISTORY=true`.
3. Análisis de fotos con IA: hoy solo es un punto de extensión apagado; no se adjunta ninguna imagen como "conocimiento confirmado".
4. No hay embeddings vectoriales (fuera del requisito inicial; la tabla de equivalencias deja lugar a incorporarlos después).
5. Sin i18n: los textos siguen hardcodeados en español rioplatense, como el resto de la app.
6. Calibrar los umbrales de confianza con datos reales antes de publicar porcentajes. Hoy solo hay estados cualitativos.
