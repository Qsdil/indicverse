from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# The pattern of a text that goes to the database. Postgres cannot store the character NUL.
NO_NUL = r"^[^\x00]*$"


class AppError(Exception):
    """An error that the API shows to the client as JSON."""

    def __init__(
        self, status: int, code: str, message: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.extra = extra
        self.status = status
        self.code = code
        self.message = message


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, error: AppError) -> JSONResponse:
        content: dict[str, Any] = {"error": {"code": error.code, "message": error.message}}
        if error.extra:
            content.update(error.extra)
        return JSONResponse(status_code=error.status, content=content)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        # A text that is too long for the quote body has the same code as a text that is empty.
        if request.url.path == "/api/v1/quote/check" and any(
            tuple(item["loc"]) == ("body", "text") and item["type"] == "string_too_long"
            for item in error.errors()
        ):
            return await handle_app_error(
                request, AppError(422, "invalid_text", "Give text of 1 to 1000 characters.")
            )
        # The field "detail" names each incorrect field. It does not have the input, because the
        # input can be a password, or a value that JSON cannot write.
        return JSONResponse(
            status_code=422,
            content={
                "error": {"code": "invalid_request", "message": "The request is not valid."},
                "detail": [
                    {key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()
                ],
            },
        )
