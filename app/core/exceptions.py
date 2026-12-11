from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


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
    async def domain_exception_handler(_request: Request, exc: DomainException) -> JSONResponse:
        error_payload: dict[str, str] = {"code": exc.code, "message": exc.message}
        if exc.hint:
            error_payload["hint"] = exc.hint
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": error_payload},
        )
