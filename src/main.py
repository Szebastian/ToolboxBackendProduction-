from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
import threading
from dotenv import load_dotenv

load_dotenv()

from src.features.delegation_tokens.infrastructure.routers.delegation_router import router as delegation_router
from src.features.vehicles.infrastructure.routers.vehicle_router import router as vehicle_router
from src.features.parts_request.infrastructure.routers.parts_request_router import router as parts_request_router
from src.features.vendor_quoting.infrastructure.routers.vendor_quoting_router import router as vendor_quoting_router
from src.features.orders.infrastructure.routers.order_router import router as order_router
from src.features.catalog.infrastructure.routers.catalog_router import router as catalog_router
from src.features.smart_search.infrastructure.routers.smart_search_router import router as smart_search_router
from src.features.ml.infrastructure.routers.ml_router import router as ml_router
from src.features.uploads.infrastructure.routers.upload_router import router as upload_router
from src.features.mechanics.infrastructure.routers.mechanic_router import router as mechanic_router
from src.features.stores.infrastructure.routers.store_router import router as store_router
from src.features.stores.infrastructure.routers.inventory_router import router as inventory_router
from src.features.cedula_extraccion.infrastructure.routers.cedula_router import router as cedula_router
from src.features.auth_registro.infrastructure.routers.auth_router import router as auth_router
from src.features.payments.infrastructure.routers.payment_router import router as payment_router
from src.features.logistics.infrastructure.routers.logistics_router import router as logistics_router
from src.features.governance.infrastructure.routers.governance_router import router as governance_router

logger = logging.getLogger(__name__)


def _warm_up_ocr():
    """Precarga el modelo OCR en un hilo aparte al arrancar.

    Sin esto, la primera subida de foto grande pagaba el costo de carga del
    modelo ONNX dentro del request y la pantalla del usuario "se quedaba
    cargando". Best-effort: si falla, el OCR sigue siendo lazy en get_ocr().
    """
    try:
        from src.shared_kernel.infrastructure.ocr.local_ocr import get_ocr

        get_ocr()
        logger.info("OCR local precargado (RapidOCR)")
    except Exception as exc:
        logger.warning("No se pudo precargar el OCR local: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    threading.Thread(target=_warm_up_ocr, daemon=True).start()
    yield


app = FastAPI(
    title="Toolbox Backend API",
    description="API RESTful en Python (FastAPI) para el Marketplace Hiperlocal de Autopartes Toolbox",
    version="1.0.0",
    lifespan=lifespan,
)

# Configuración de CORS: orígenes explícitos desde CORS_ORIGINS (separados por coma).
# Nunca "*" con credentials: el navegador lo rechaza y deja la API abierta a cualquier sitio.
_origins = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
]
if os.getenv("FRONTEND_URL"):
    _origins.append(os.getenv("FRONTEND_URL").strip())

# Agregamos dominios oficiales que siempre deben estar permitidos
_official_origins = [
    "https://hoyrepuestos.com",
    "https://www.hoyrepuestos.com",
]
for origin in _official_origins:
    if origin not in _origins:
        _origins.append(origin)

if not _origins:
    if os.getenv("RENDER"):
        # En producción no permitimos fallbacks a localhost por seguridad.
        # Se deben configurar CORS_ORIGINS o FRONTEND_URL en el dashboard de Render.
        _origins = []
    else:
        _origins = [
            "http://localhost:4300",
            "http://127.0.0.1:4300",
        ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],  # Permitir todos los métodos (GET, POST, OPTIONS, etc.)
    allow_headers=["*", "X-Admin-Demo-Token"],  # El panel admin usa este encabezado para habilitar Mi Stock.
    allow_private_network=True,
    max_age=3600,
)


@app.middleware("http")
async def private_network_access(request, call_next):
    """Preflight extra que Chrome exige para sitios públicos que golpean un
    backend privado (ej: la web publicada en Netlify probando contra este
    backend corriendo en localhost). Sin esto, el navegador cancela la llamada
    aunque el CORS esté bien configurado."""
    respuesta = await call_next(request)
    if request.headers.get("access-control-request-private-network"):
        respuesta.headers["Access-Control-Allow-Private-Network"] = "true"
    return respuesta

# Healthcheck para Render
@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
        "service": "toolbox-backend-api-python"
    }

# Montar Routers de cada Vertical Slice bajo /api/v1
app.include_router(delegation_router, prefix="/api/v1")
app.include_router(vehicle_router, prefix="/api/v1")
app.include_router(parts_request_router, prefix="/api/v1")
app.include_router(vendor_quoting_router, prefix="/api/v1")
app.include_router(order_router, prefix="/api/v1")
app.include_router(catalog_router, prefix="/api/v1")
app.include_router(smart_search_router, prefix="/api/v1")
app.include_router(ml_router, prefix="/api/v1")
app.include_router(upload_router, prefix="/api/v1")
app.include_router(mechanic_router, prefix="/api/v1")
app.include_router(store_router, prefix="/api/v1")
app.include_router(inventory_router, prefix="/api/v1")
app.include_router(cedula_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(payment_router, prefix="/api/v1")
app.include_router(logistics_router, prefix="/api/v1")
app.include_router(governance_router, prefix="/api/v1")

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 10000))
    uvicorn.run("src.main:app", host="0.0.0.0", port=port, reload=True)
