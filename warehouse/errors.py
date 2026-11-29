"""Consistent JSON error responses.

Every error returned by the API has the shape::

    {"error": {"code": "...", "message": "...", "fields": {...}}, "detail": "..."}

`detail` mirrors `message` for clients that expect DRF's default key.
"""
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler


class ConflictError(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current warehouse state."
    default_code = "conflict"

    def __init__(self, message: str, code: str = "conflict", fields: dict | None = None):
        super().__init__(detail=message, code=code)
        self.error_code = code
        self.fields = fields or {}


def _flatten(detail):
    if isinstance(detail, list):
        return [str(item) for item in detail]
    if isinstance(detail, dict):
        return {key: _flatten(value) for key, value in detail.items()}
    return [str(detail)]


def api_exception_handler(exc, context):
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    response = exception_handler(exc, context)
    if response is None:
        return None

    fields: dict = {}
    if isinstance(exc, ConflictError):
        code = exc.error_code
        message = str(exc.detail)
        fields = _flatten(exc.fields) if exc.fields else {}
    elif isinstance(exc, exceptions.ValidationError):
        code = "validation_error"
        detail = exc.detail
        if isinstance(detail, dict):
            fields = _flatten(detail)
            non_field = fields.pop("non_field_errors", None)
            first = non_field[0] if non_field else None
            if first is None:
                for key, msgs in fields.items():
                    if msgs:
                        first = f"{key}: {msgs[0]}" if isinstance(msgs, list) else f"{key}: {msgs}"
                        break
            message = first or "Invalid input."
        else:
            msgs = _flatten(detail)
            message = msgs[0] if msgs else "Invalid input."
    else:
        code = getattr(exc, "default_code", "error")
        if isinstance(exc, exceptions.NotAuthenticated) or isinstance(exc, exceptions.AuthenticationFailed):
            code = "not_authenticated"
            response.status_code = status.HTTP_401_UNAUTHORIZED
        elif isinstance(exc, exceptions.PermissionDenied):
            code = "permission_denied"
        detail = getattr(exc, "detail", None)
        message = str(detail) if detail is not None else "Request failed."

    return Response(
        {"error": {"code": code, "message": message, "fields": fields}, "detail": message},
        status=response.status_code,
        headers={k: v for k, v in response.items()},
    )
