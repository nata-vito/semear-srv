from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_membership, get_current_tenant
from app.modules.ai.extractors import extract_receipt_for_tenant
from app.modules.ai.schemas import ReceiptExtractionResponse
from app.modules.finance.repository import validate_receipt_file
from app.modules.identity.models import TenantMembership
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/ai", tags=["AI Receipt Extraction"])


@router.post(
    "/extract-receipt",
    response_model=ReceiptExtractionResponse,
    operation_id="ai_extract_receipt",
    summary="Analisa comprovante/PDF enviado pelo membro e sugere valor, data, forma e categoria",
)
async def extract_receipt_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    receipt: Annotated[UploadFile, File()],
) -> ReceiptExtractionResponse:
    file_bytes = await receipt.read()
    validate_receipt_file(receipt.content_type, len(file_bytes), receipt.filename)
    return await extract_receipt_for_tenant(
        db=db,
        tenant_id=tenant.id,
        file_bytes=file_bytes,
        content_type=receipt.content_type or "application/octet-stream",
        filename=receipt.filename or "comprovante",
    )
