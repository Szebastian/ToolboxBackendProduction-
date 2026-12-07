import uuid
from fastapi import Depends, APIRouter, Form, HTTPException, UploadFile, File, status
from starlette.concurrency import run_in_threadpool
from src.shared_kernel.domain.anti_bypass import detect_bypass
from src.shared_kernel.infrastructure.media.image_scan import sanitize_image, scan_image
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client

router = APIRouter(
    dependencies=[Depends(usuario_actual)],prefix="/uploads", tags=["Uploads"])

BUCKET = "part-photos"
MAX_BYTES = 8 * 1024 * 1024  # 8 MB
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
UPLOAD_KINDS = {"part", "proof"}


@router.post("/photo", status_code=status.HTTP_201_CREATED)
async def upload_photo(file: UploadFile = File(...), kind: str = Form("part")):
    """Sube una foto a Supabase Storage y devuelve su URL pública.

    `kind=part` es una foto pública del marketplace (pieza del comprador o
    repuesto real del vendedor): se le quitan metadatos y se escanea el texto
    visible para bloquear teléfonos, enlaces o redes. `kind=proof` es un
    comprobante privado de transferencia: solo se limpian los metadatos.
    """
    if kind not in UPLOAD_KINDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tipo de subida inválido.")
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Formato no permitido ({file.content_type}). Usá JPG, PNG, WEBP o GIF."
        )

    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La imagen supera los 8 MB.")

    # El nombre del archivo también es un vector de bypass (ej. "2804123456.jpg").
    filename_findings = detect_bypass(file.filename, strict_phone=True)
    if filename_findings:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El nombre del archivo contiene datos de contacto. Renombralo antes de subirlo."
        )

    sanitized = sanitize_image(data, file.content_type, file.filename or "")

    scan_status = "not_applicable"
    if kind == "part":
        findings = await run_in_threadpool(scan_image, sanitized.data)
        if findings:
            kinds = sorted({f.label() for f in findings})
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"La foto muestra {' y '.join(kinds)}. "
                    "Subí una imagen sin teléfonos, enlaces ni marcas de agua comerciales."
                ),
            )
        scan_status = "clean"

    path = f"{uuid.uuid4().hex}.{sanitized.extension}"

    try:
        supabase = get_supabase_admin_client()
        supabase.storage.from_(BUCKET).upload(
            path, sanitized.data, {"content-type": sanitized.content_type, "upsert": "false"}
        )
        url = supabase.storage.from_(BUCKET).get_public_url(path)
        return {
            "success": True,
            "data": {
                "url": url,
                "path": path,
                "antiBypass": {
                    "textScan": scan_status,
                    "metadataStripped": sanitized.metadata_stripped,
                },
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
