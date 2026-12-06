"""Errors of the versioned API in one stable shape.

Every error answers with ``{"code", "message", "details", "retryable"}`` and,
when a job is concerned, ``"job_id"`` (spec/02). The status is one the
specification fixes: 400 invalid, 401 and 403 authentication and rights (404
for an object the caller may not see), 409 stale or conflicting, 413 too
large, 429 throttled, 422 a contract the service refuses.

A message is written for the caller and names nothing internal: no path, no
secret, no exception. A service raises ``ApiError`` with what the caller may
read; anything else that escapes becomes a 500 without detail.

This module defines types only: no input or output. Rendering is the entry
point's work (``travelbook.api.http``).
"""

from __future__ import annotations

from typing import Any

# Status codes the specification fixes.
INVALID = 400
UNAUTHENTICATED = 401
FORBIDDEN = 403
NOT_FOUND = 404
METHOD_NOT_ALLOWED = 405
CONFLICT = 409
TOO_LARGE = 413
UNPROCESSABLE = 422
THROTTLED = 429
INTERNAL_ERROR = 500


class ApiError(Exception):
    """A refusal the caller can read: a stable code, a message, a status."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        job_id: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        # Field names with explanations, or facts the caller needs to decide
        # what to do next (for example the revision that is current).
        self.details = details
        self.retryable = retryable
        self.job_id = job_id

    def payload(self) -> dict[str, Any]:
        """The JSON body of the response."""
        body: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "details": self.details,
            "retryable": self.retryable,
        }
        if self.job_id is not None:
            body["job_id"] = self.job_id
        return body


def invalid(message: str, details: dict[str, Any] | None = None) -> ApiError:
    """400: the request is malformed or fails validation."""
    return ApiError("invalid", message, INVALID, details)


def unreadable(message: str = "The request could not be read.") -> ApiError:
    """400: a request the server itself refused to read, before any view."""
    return ApiError("invalid", message, INVALID)


def unauthenticated(message: str = "Sign in to use the API.") -> ApiError:
    """401: no session."""
    return ApiError("unauthenticated", message, UNAUTHENTICATED)


def forbidden(message: str = "This request is not allowed.") -> ApiError:
    """403: signed in, but not allowed to do this here."""
    return ApiError("forbidden", message, FORBIDDEN)


def csrf_failed(message: str = "The request lacks a valid CSRF token.") -> ApiError:
    """403: a state change without the token of the session."""
    return ApiError("csrf_failed", message, FORBIDDEN)


def not_found(message: str = "Not found.") -> ApiError:
    """404: absent, or not something the caller may see. The two are not told apart."""
    return ApiError("not_found", message, NOT_FOUND)


def method_not_allowed(allowed: list[str]) -> ApiError:
    """405: the path exists, the method does not."""
    return ApiError(
        "method_not_allowed",
        "Method not allowed. Allowed: " + ", ".join(sorted(allowed)) + ".",
        METHOD_NOT_ALLOWED,
    )


def conflict(message: str, details: dict[str, Any] | None = None) -> ApiError:
    """409: the request conflicts with the state (a stale version, a replay with
    another body)."""
    return ApiError("conflict", message, CONFLICT, details)


def too_large(message: str = "The request body is larger than the server reads.") -> ApiError:
    """413: above an upload limit."""
    return ApiError("too_large", message, TOO_LARGE)


def unprocessable(code: str, message: str, details: dict[str, Any] | None = None) -> ApiError:
    """422: a contract the service refuses, under the caller's own code
    (``invalid_contract``, ``no_fit``)."""
    return ApiError(code, message, UNPROCESSABLE, details)


def throttled(message: str, retryable: bool = True) -> ApiError:
    """429: over a rate limit; the same request may succeed later."""
    return ApiError("throttled", message, THROTTLED, retryable=retryable)


def internal_error() -> ApiError:
    """500: nothing about the cause reaches the caller."""
    return ApiError(
        "internal_error",
        "The server could not complete the request.",
        INTERNAL_ERROR,
        retryable=True,
    )
