from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logging import emit_log, get_request_id


class DomainException(Exception):
    def __init__(
        self,
        message: str,
        code: str = "DOMAIN_ERROR",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        hint: str | None = None,
    ) -> None:
        self.message = message
        self.code = code
        self.status_code = status_code
        self.hint = hint
        super().__init__(message)


class TenantNotFoundException(DomainException):
    def __init__(self, domain: str) -> None:
        super().__init__(
            message=f"Nenhuma igreja ativa encontrada para o domínio '{domain}'.",
            code="TENANT_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
            hint="Verifique o cabeçalho X-Tenant-Domain, o domínio customizado ou use uma X-API-Key vinculada à igreja.",
        )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainException)
    async def domain_exception_handler(request: Request, exc: DomainException) -> JSONResponse:
        req_id = get_request_id()
        error_payload: dict[str, str] = {"code": exc.code, "message": exc.message}
        if exc.hint:
            error_payload["hint"] = exc.hint
        if req_id:
            error_payload["request_id"] = req_id

        emit_log(
            "error.domain",
            level="ERROR" if exc.status_code >= 500 else "WARNING",
            category="error",
            code=exc.code,
            status=exc.status_code,
            message=exc.message,
            hint=exc.hint,
            method=request.method,
            path=request.url.path,
        )
        headers = {"X-Request-ID": req_id} if req_id else None
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": error_payload},
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = get_request_id()
        errors = exc.errors()
        fields = [
            ".".join(str(part) for part in err.get("loc", []))
            for err in errors
            if err.get("loc")
        ]
        emit_log(
            "error.validation",
            level="WARNING",
            category="error",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            method=request.method,
            path=request.url.path,
            fields=fields,
            error_count=len(errors),
        )
        headers = {"X-Request-ID": req_id} if req_id else None
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": errors},
            headers=headers,
        )
