import os
from fastapi import Depends, APIRouter, HTTPException, status
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
from src.features.delegation_tokens.application.dtos.delegation_dtos import DelegateRequestInputDTO
from src.features.delegation_tokens.application.delegate_request_to_mechanic_use_case import DelegateRequestToMechanicUseCase
from src.features.delegation_tokens.infrastructure.adapters.supabase_delegation_token_repository import SupabaseDelegationTokenRepository
from src.features.delegation_tokens.infrastructure.adapters.panel_outbox_notifier import PanelOutboxNotifier
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client

router = APIRouter(
    dependencies=[Depends(usuario_actual)],prefix="/delegations", tags=["Delegation Tokens"])

def get_delegate_use_case() -> DelegateRequestToMechanicUseCase:
    supabase = get_supabase_admin_client()
    repo = SupabaseDelegationTokenRepository(supabase)
    notifier = PanelOutboxNotifier(supabase)
    frontend_url = os.getenv("FRONTEND_URL")
    if not frontend_url:
        # En producción Render/Netlify, FRONTEND_URL es OBLIGATORIA.
        # Solo caemos a localhost si no estamos en un entorno de servidor.
        if os.getenv("RENDER"):
            raise RuntimeError("ERROR: FRONTEND_URL no configurada en Render")
        frontend_url = "http://localhost:4300"
    return DelegateRequestToMechanicUseCase(repo, notifier, frontend_url)

@router.post("/delegate", status_code=status.HTTP_201_CREATED)
async def delegate_request(payload: DelegateRequestInputDTO):
    try:
        use_case = get_delegate_use_case()
        result = await use_case.execute(payload)
        return {"success": True, "data": result}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
