import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import time
from email.message import EmailMessage

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.rate_limit import limitar
import asyncio

router = APIRouter(prefix="/auth", tags=["Auth"])

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _capitalizar(texto: str) -> str:
    """'preston' → 'Preston'. Respeta las palabras que ya están bien escritas
    (O'Connor, McDonald, Martínez) y las minúsculas conectivas típicas."""
    conectivas = {"de", "del", "la", "las", "los", "y", "e", "van", "von", "di", "da"}

    def cap(palabra: str) -> str:
        if not palabra:
            return palabra
        restante = palabra[1:]
        # Ya tiene mayúsculas internas (O'Connor, Martínez) → se deja como vino
        if any(c.isupper() for c in restante):
            return palabra
        return palabra[0].upper() + restante

    palabras = texto.strip().split()
    for i, p in enumerate(palabras):
        palabras[i] = cap(p) if p.lower() not in conectivas or i == 0 else p.lower()
    return " ".join(palabras)


class VehiculoRegistroDTO(BaseModel):
    """Datos de la Cédula Verde extraídos por visión (opcionales)."""
    dominio: str | None = None
    marca: str | None = None
    modelo: str | None = None
    modelo_detalle: str | None = None
    tipo_carroceria: str | None = None
    chasis: str | None = None
    motor_codigo: str | None = None


class RegistroDTO(BaseModel):
    email: str
    password: str = Field(min_length=6)
    nombre: str = Field(min_length=1)
    apellido: str = Field(min_length=1)
    whatsapp: str | None = None
    vehiculo: VehiculoRegistroDTO | None = None

    @classmethod
    def validar_email(cls, email: str) -> bool:
        return bool(_EMAIL_RE.match(email))


@router.post("/registro", status_code=status.HTTP_201_CREATED)
async def registrar_usuario(payload: RegistroDTO, request: Request):
    """Alta real del nuevo usuario: auth.users + profiles (+ vehículo de la cédula si vino).

    Usa service_role (backend confiable). El email queda confirmado para que el
    usuario pueda iniciar sesión sin verificar (demo).
    """
    limitar(request, maximo=5)  # máx 5 cuentas por IP por hora
    supabase = get_supabase_admin_client()

    if not RegistroDTO.validar_email(payload.email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email inválido.")

    nombre_cap = _capitalizar(payload.nombre)
    apellido_cap = _capitalizar(payload.apellido)
    nombre_completo = f"{nombre_cap} {apellido_cap}".strip()

    # 1) Crear usuario en Supabase Auth
    try:
        creado = supabase.auth.admin.create_user({
            "email": payload.email,
            "password": payload.password,
            "email_confirm": True,
            "user_metadata": {
                "nombre": nombre_cap,
                "apellido": apellido_cap,
                "whatsapp": payload.whatsapp,
            },
        })
    except Exception as e:
        detalle = str(e)
        if "already registered" in detalle or "already been registered" in detalle:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ese email ya tiene una cuenta creada.")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"No se pudo crear el usuario: {detalle}")

    uid = creado.user.id

    # 2) Perfil en public.profiles. El trigger handle_new_user ya inserta la fila
    # al crear el usuario de Auth, así que usamos upsert para completar/corregir
    # los datos (idempotente, sin choque de clave primaria).
    try:
        await asyncio.to_thread(supabase.table("profiles").upsert({
            "id": uid,
            "email": payload.email,
            "full_name": nombre_completo,
            "phone": payload.whatsapp,
            "role": "customer",
        }).execute)
    except Exception as e:
        # El usuario de auth quedó creado; informamos para no duplicar en reintentos
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Usuario creado en Auth ({uid}) pero falló el perfil: {e}",
        )

    # 3) Vehículo desde la Cédula Verde (si se pudieron leer los datos mínimos)
    vehiculo_creado = None
    v = payload.vehiculo
    if v and v.dominio and v.marca and v.modelo:
        # Año desde modelo_detalle ("Generación B6 (Año 2006)") o default 2010
        anio = None
        if v.modelo_detalle:
            m = re.search(r"(19|20)\d{2}", v.modelo_detalle)
            anio = int(m.group(0)) if m else None
        datos_vehiculo = {
            "owner_id": uid,
            "license_plate": v.dominio[:12],
            "vin": (v.chasis or None),
            "brand": v.marca[:60],
            "model": f"{v.modelo}{' · ' + v.tipo_carroceria if v.tipo_carroceria else ''}"[:60],
            "year": anio or 2010,
            "engine_details": (f"{v.motor_codigo} · {v.modelo_detalle}" if v.motor_codigo else v.modelo_detalle),
        }
        try:
            resp = await asyncio.to_thread(supabase.table("vehicles").insert(datos_vehiculo).execute)
            vehiculo_creado = resp.data[0] if resp.data else None
        except Exception as e:
            # No bloquea la cuenta: el auto se puede agregar después desde el panel
            vehiculo_creado = {"error": f"El vehículo no se pudo guardar: {e}"}

    return {
        "success": True,
        "data": {
            "id": uid,
            "email": payload.email,
            "full_name": nombre_completo,
            "phone": payload.whatsapp,
            "vehiculo": vehiculo_creado,
        },
    }


class AdminDemoSolicitarPinDTO(BaseModel):
    email: str


class AdminDemoVerificarPinDTO(BaseModel):
    pin: str = Field(min_length=4, max_length=12)
    email: str


_ADMIN_DEMO_EMAIL_ENV = os.getenv("ADMIN_DEMO_EMAIL", "sebastianmarcoscontreras@gmail.com").strip().lower()
_ALLOWED_ADMIN_EMAILS = {
    _ADMIN_DEMO_EMAIL_ENV,
    "sebastianmarcoscontreras@gmail.com",
    "juanmaolmedoc@gmail.com",
    "admin.comodoro@toolbox.dev",
}

# Permitir agregar más via env var (separadas por coma)
_extra_emails = os.getenv("ADMIN_DEMO_EMAILS_ALLOWED", "")
if _extra_emails:
    for e in _extra_emails.split(","):
        if e.strip():
            _ALLOWED_ADMIN_EMAILS.add(e.strip().lower())

_ADMIN_PIN_TTL_SEG = 600
_ADMIN_PINS: dict[str, list[tuple[str, float, int]]] = {}
_ADMIN_SESSION_TTL_SEG = 8 * 60 * 60


def _admin_session_secret() -> bytes:
    secret = (
        os.getenv("ADMIN_DEMO_SESSION_SECRET", "").strip()
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    )
    if not secret or secret in {"your-supabase-service-role-key", "placeholder-key"}:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Falta configurar ADMIN_DEMO_SESSION_SECRET o SUPABASE_SERVICE_ROLE_KEY para firmar la sesión de Administración.",
        )
    return secret.encode("utf-8")


def _codificar_segmento_token(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _crear_token_sesion_admin(email: str) -> str:
    payload = _codificar_segmento_token(json.dumps({
        "email": email,
        "exp": int(time.time()) + _ADMIN_SESSION_TTL_SEG,
    }, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(_admin_session_secret(), payload.encode("ascii"), hashlib.sha256).digest()
    return f"{payload}.{_codificar_segmento_token(signature)}"


def _enviar_email_pin(destinatario: str, pin: str) -> None:
    """Envía el PIN de 6 dígitos por Resend o SMTP (Gmail/custom)."""
    asunto = "Hoy es un gran día para avanzar 🚀 Tu PIN de Hoy Repuestos"
    cuerpo_texto = (
        f"¡Hola! Hoy es un buen día para conseguir tus repuestos.\n\n"
        f"Tu código de acceso para el panel de Hoy Repuestos es: {pin}\n\n"
        f"Este código vence en 10 minutos por tu seguridad."
    )
    cuerpo_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <style>
            .email-container {{
                font-family: 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
                max-width: 500px;
                margin: 0 auto;
                padding: 30px;
                border: 1px solid #f0f0f0;
                border-radius: 16px;
                color: #2d3436;
                background-color: #ffffff;
            }}
            .header {{
                text-align: center;
                padding-bottom: 25px;
            }}
            .brand-name {{
                color: #e63946;
                margin: 0;
                font-size: 28px;
                font-weight: 800;
                letter-spacing: -0.5px;
            }}
            .tagline {{
                color: #636e72;
                font-size: 14px;
                margin-top: 5px;
                font-style: italic;
            }}
            .content {{
                padding: 20px 0;
                text-align: center;
                border-top: 2px solid #f9f9f9;
                border-bottom: 2px solid #f9f9f9;
            }}
            .greeting {{
                font-size: 18px;
                font-weight: 600;
                margin-bottom: 10px;
            }}
            .pin-container {{
                background-color: #f8f9fa;
                border: 2px solid #e63946;
                border-radius: 12px;
                padding: 25px;
                margin: 25px 0;
                display: inline-block;
                box-shadow: 0 4px 6px rgba(230, 57, 70, 0.1);
            }}
            .pin-code {{
                font-size: 48px;
                font-weight: 900;
                letter-spacing: 10px;
                color: #1d3557;
                margin: 0;
            }}
            .security-note {{
                font-size: 13px;
                color: #b2bec3;
                margin-top: 20px;
            }}
            .footer {{
                text-align: center;
                font-size: 12px;
                color: #a4b0be;
                padding-top: 25px;
            }}
        </style>
    </head>
    <body>
        <div class="email-container">
            <div class="header">
                <h1 class="brand-name">Hoy Repuestos</h1>
                <p class="tagline">"Porque hoy es un buen día para pedir repuestos"</p>
            </div>
            <div class="content">
                <p class="greeting">¡Hola! 🚀</p>
                <p>Estás a un paso de ingresar. Usá el siguiente PIN de seguridad para verificar tu acceso:</p>
                <div class="pin-container">
                    <p class="pin-code">{pin}</p>
                </div>
                <p class="security-note">Este código es de uso único y vencerá en 10 minutos.</p>
            </div>
            <div class="footer">
                <p>Desarrollado por <strong>Toolbox Patagonia</strong> para Hoy Repuestos</p>
            </div>
        </div>
    </body>
    </html>
    """

    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    if resend_key:
        from_email = os.getenv("RESEND_FROM_EMAIL", "Hoy Repuestos <onboarding@resend.dev>").strip()
        r = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {resend_key}"},
            json={
                "from": from_email,
                "to": [destinatario],
                "subject": asunto,
                "text": cuerpo_texto,
                "html": cuerpo_html
            },
            timeout=15.0,
        )
        if r.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Error al enviar email con Resend: {r.text}",
            )
        return

    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    if smtp_user and smtp_pass:
        smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        msg = EmailMessage()
        msg["Subject"] = asunto
        msg["From"] = os.getenv("SMTP_FROM", smtp_user).strip()
        msg["To"] = destinatario
        msg.set_content(cuerpo_texto)
        msg.add_alternative(cuerpo_html, subtype='html')

        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Falta configurar SMTP_USER y SMTP_PASS (o RESEND_API_KEY) en toolbox-backend/.env para enviar el PIN por correo.",
    )


@router.post("/admin-demo/solicitar-pin")
async def solicitar_pin_admin(payload: AdminDemoSolicitarPinDTO, request: Request):
    """Genera un PIN de 6 dígitos y lo envía al correo del administrador autorizado."""
    limitar(request, maximo=5, ambito="admin-demo-solicitar-pin")
    email = payload.email.strip().lower()

    if email not in _ALLOWED_ADMIN_EMAILS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Este correo no está autorizado para acceder a las demos."
        )

    pin = f"{secrets.randbelow(900000) + 100000}"
    ahora = time.time()
    pins_activos = [
        registro for registro in _ADMIN_PINS.get(email, [])
        if registro[1] > ahora
    ]
    pins_activos.append((pin, ahora + _ADMIN_PIN_TTL_SEG, 0))
    _ADMIN_PINS[email] = pins_activos
    try:
        _enviar_email_pin(email, pin)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"No se pudo enviar el correo al administrador: {e}",
        )
    return {"success": True, "data": {"enviado": True}}


@router.post("/admin-demo/verificar-pin")
async def verificar_pin_admin(payload: AdminDemoVerificarPinDTO, request: Request):
    """Valida el PIN de 6 dígitos enviado al correo del administrador."""
    limitar(request, maximo=10, ambito="admin-demo-verificar-pin")
    email = payload.email.strip().lower()
    ahora = time.time()
    pins_activos = [
        registro for registro in _ADMIN_PINS.get(email, [])
        if registro[1] > ahora
    ]
    if not pins_activos:
        _ADMIN_PINS.pop(email, None)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Primero solicitá un PIN al correo.")

    pin_ingresado = payload.pin.strip()
    coincidencia = next(
        (i for i, registro in enumerate(pins_activos) if secrets.compare_digest(pin_ingresado, registro[0])),
        None,
    )
    if coincidencia is None:
        _ADMIN_PINS[email] = [
            (pin, expira, min(intentos + 1, 5)) for pin, expira, intentos in pins_activos
        ]
        if all(intentos >= 5 for _, _, intentos in _ADMIN_PINS[email]):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Demasiados intentos. Solicitá un PIN nuevo.")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="PIN incorrecto.")

    pin_real, expira, intentos = pins_activos[coincidencia]
    if intentos >= 5:
        pins_activos.pop(coincidencia)
        if pins_activos:
            _ADMIN_PINS[email] = pins_activos
        else:
            _ADMIN_PINS.pop(email, None)
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Demasiados intentos. Solicitá un PIN nuevo.")

    pins_activos.pop(coincidencia)
    if pins_activos:
        _ADMIN_PINS[email] = pins_activos
    else:
        _ADMIN_PINS.pop(email, None)
    token = _crear_token_sesion_admin(email)
    return {"success": True, "data": {"autorizado": True, "email": email, "admin_token": token}}


def validar_sesion_admin_demo(token: str | None) -> str:
    """Valida una sesión firmada emitida tras verificar el PIN del admin."""
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Iniciá sesión como administrador.")

    try:
        payload_segment, signature_segment = token.split(".", maxsplit=1)
        signature = base64.urlsafe_b64decode(signature_segment + "=" * (-len(signature_segment) % 4))
        expected_signature = hmac.new(
            _admin_session_secret(),
            payload_segment.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(signature, expected_signature):
            raise ValueError("firma inválida")
        payload = base64.urlsafe_b64decode(payload_segment + "=" * (-len(payload_segment) % 4))
        session = json.loads(payload)
        email = session["email"]
        expires_at = session["exp"]
        if (
            not isinstance(email, str)
            or email not in _ALLOWED_ADMIN_EMAILS
            or not isinstance(expires_at, int)
            or expires_at <= time.time()
        ):
            raise ValueError("sesión vencida o no autorizada")
    except (HTTPException,):
        raise
    except (ValueError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La sesión de administrador venció. Volvé a ingresar.")
    return email
