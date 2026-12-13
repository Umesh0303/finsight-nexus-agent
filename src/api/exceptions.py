"""Centralized exception types and FastAPI exception handlers."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.config.logging import get_logger
from src.schemas.common import ErrorResponse

logger = get_logger(__name__)


class AppError(Exception):
    """Base application exception with structured HTTP mapping."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "internal_error",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


class AuthenticationError(AppError):
    """Raised when bearer authentication is missing, expired, malformed, or invalid (401)."""

    def __init__(
        self,
        message: str = "Authentication required.",
        *,
        error_code: str = "authentication_failed",
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=error_code,
        )


class AuthorizationError(AppError):
    """Raised when an authenticated user/agent lacks permission (403)."""

    def __init__(
        self,
        message: str = "Access denied.",
        *,
        error_code: str = "access_denied",
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code=error_code,
        )


class ResourceNotFoundError(AppError):
    """Raised when a requested resource does not exist within authorized scope (404)."""

    def __init__(
        self,
        message: str = "Requested resource was not found.",
        *,
        error_code: str = "not_found",
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=error_code,
        )


def _correlation_id_from_request(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach centralized exception handlers to the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        correlation_id = _correlation_id_from_request(request)
        logger.warning(
            "application_exception",
            error_code=exc.error_code,
            status_code=exc.status_code,
            path=request.url.path,
            correlation_id=correlation_id,
        )
        payload = ErrorResponse(
            error_code=exc.error_code,
            message=exc.message,
            details=exc.details,
            correlation_id=correlation_id,
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        correlation_id = _correlation_id_from_request(request)
        logger.info(
            "request_validation_failed",
            path=request.url.path,
            error_count=len(exc.errors()),
            correlation_id=correlation_id,
        )
        sanitized_errors = [
            {
                **err,
                **(
                    {
                        "ctx": {
                            k: str(v) if isinstance(v, Exception) else v
                            for k, v in err["ctx"].items()
                        }
                    }
                    if isinstance(err.get("ctx"), dict)
                    else {}
                ),
            }
            for err in exc.errors()
        ]
        payload = ErrorResponse(
            error_code="validation_error",
            message="Request validation failed.",
            details=sanitized_errors,
            correlation_id=correlation_id,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=payload.model_dump(mode="json"),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        correlation_id = _correlation_id_from_request(request)
        payload = ErrorResponse(
            error_code=f"http_{exc.status_code}",
            message=str(exc.detail),
            correlation_id=correlation_id,
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        correlation_id = _correlation_id_from_request(request)
        logger.exception(
            "unhandled_exception",
            path=request.url.path,
            exc_type=type(exc).__name__,
            correlation_id=correlation_id,
        )
        payload = ErrorResponse(
            error_code="internal_server_error",
            message="An unexpected internal error occurred.",
            correlation_id=correlation_id,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=payload.model_dump(mode="json"),
        )
