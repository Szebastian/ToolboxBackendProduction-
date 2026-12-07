from typing import Any, Dict, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.features.parts_request.application.create_parts_request_use_case import (
    CreatePartsRequestInputDTO,
    CreatePartsRequestUseCase,
)
from src.features.parts_request.infrastructure.adapters.supabase_parts_request_repository import (
    SupabasePartsRequestRepository,
)
from src.shared_kernel.domain.anti_bypass import assert_clean_text
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/parts-requests", tags=["Parts Requests"]
)


def get_parts_request_repo() -> SupabasePartsRequestRepository:
    return SupabasePartsRequestRepository(get_supabase_admin_client())


class DraftPayloadDTO(BaseModel):
    draft_payload: Dict[str, Any] = Field(..., alias="draftPayload")

    class Config:
        populate_by_name = True


class OwnerApprovalDTO(BaseModel):
    approved: bool = True


class CreateClarificationDTO(BaseModel):
    sender_role: str = Field(..., alias="senderRole", pattern="^(buyer|mechanic|vendor)$")
    sender_id: Optional[str] = Field(None, alias="senderId")
    question_code: str = Field(..., alias="questionCode", min_length=2, max_length=60)
    question_text: str = Field(..., alias="questionText", min_length=3, max_length=400)

    class Config:
        populate_by_name = True


class AnswerClarificationDTO(BaseModel):
    answer_text: Optional[str] = Field(None, alias="answerText", max_length=400)
    answer_photo_url: Optional[str] = Field(None, alias="answerPhotoUrl")

    class Config:
        populate_by_name = True


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_request(payload: CreatePartsRequestInputDTO):
    try:
        repo = get_parts_request_repo()
        use_case = CreatePartsRequestUseCase(repo)
        request = await use_case.execute(payload)
        return {"success": True, "data": request}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/open")
async def list_open_requests(vendor_city: Optional[str] = Query(default=None, alias="vendorCity")):
    """Lista solicitudes abiertas respetando difusión escalonada Ola 1 (local) → Ola 2 (corredor)."""
    try:
        repo = get_parts_request_repo()
        requests = await repo.list_open_for_quoting(vendor_city=vendor_city)
        return {"success": True, "data": requests}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/customer/{customer_id}")
async def list_customer_requests(customer_id: str):
    """Lista todas las solicitudes de un comprador (incluye PENDING_OWNER_APPROVAL)."""
    try:
        repo = get_parts_request_repo()
        requests = await repo.list_by_customer(customer_id)
        return {"success": True, "data": requests}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{request_id}")
async def get_request_by_id(request_id: str):
    try:
        repo = get_parts_request_repo()
        request = await repo.find_by_id(request_id)
        if not request:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solicitud no encontrada")
        return {"success": True, "data": request}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/{request_id}/expand-wave")
async def expand_broadcast_wave(request_id: str):
    """Expande una solicitud de Ola 1 (local) a Ola 2 (corredor regional) (#19, #30)."""
    try:
        repo = get_parts_request_repo()
        updated = await repo.expand_wave(request_id)
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.patch("/{request_id}/draft")
async def save_request_draft(request_id: str, payload: DraftPayloadDTO):
    """Autoguardado de borrador de solicitud (#8)."""
    try:
        repo = get_parts_request_repo()
        updated = await repo.save_draft(request_id, payload.draft_payload)
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/{request_id}/owner-approval")
async def approve_or_reject_mechanic_list(request_id: str, payload: OwnerApprovalDTO):
    """Centro de control del titular sobre listas armadas por el mecánico (#11)."""
    try:
        repo = get_parts_request_repo()
        new_status = "OPEN_FOR_QUOTING" if payload.approved else "CANCELLED"
        await repo.update_status(request_id, new_status)
        return {"success": True, "data": {"id": request_id, "status": new_status}}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{request_id}/clarifications")
async def list_clarifications(request_id: str):
    """Consultas puntuales estructuradas dentro del panel (cero WhatsApp) (#13, #28, #33)."""
    try:
        repo = get_parts_request_repo()
        return {"success": True, "data": await repo.list_clarifications(request_id)}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/{request_id}/clarifications", status_code=status.HTTP_201_CREATED)
async def create_clarification(
    request_id: str,
    payload: CreateClarificationDTO,
    user: dict = Depends(usuario_actual),
):
    """Envía una consulta acotada con filtro anti-bypass (#13, #28, #33)."""
    try:
        assert_clean_text(payload.question_text, "consulta estructurada")
        repo = get_parts_request_repo()
        created = await repo.add_clarification({
            "id": str(uuid4()),
            "parts_request_id": request_id,
            "sender_role": payload.sender_role,
            "sender_id": payload.sender_id or user.get("id"),
            "question_code": payload.question_code,
            "question_text": payload.question_text,
        })
        return {"success": True, "data": created}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/clarifications/{clarification_id}/answer")
async def answer_clarification(clarification_id: str, payload: AnswerClarificationDTO):
    """Responde una consulta puntual con texto limpio o foto."""
    try:
        assert_clean_text(payload.answer_text, "respuesta estructurada")
        repo = get_parts_request_repo()
        answered = await repo.answer_clarification(
            clarification_id,
            answer_text=payload.answer_text,
            answer_photo_url=payload.answer_photo_url,
        )
        return {"success": True, "data": answered}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
