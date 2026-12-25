"""Structured exception hierarchy and error codes for Drive2Telegram."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class D2TErrorDetails:
    code: str
    category: str
    problem: str
    reason: str = ""
    affected: str = ""
    progress: str = ""
    temporary: bool = False
    data_safe: bool = True
    action_taken: str = ""
    recovery: str = ""
    user_action_required: bool = False
    retry_after: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class D2TError(Exception):
    """Base structured exception for all Drive2Telegram errors."""

    default_code: str = "D2T-9000"
    default_category: str = "Unexpected internal error"
    default_temporary: bool = False
    default_user_action: bool = False

    def __init__(
        self,
        problem: str,
        *,
        code: str | None = None,
        reason: str = "",
        affected: str = "",
        progress: str = "",
        temporary: bool | None = None,
        data_safe: bool = True,
        action_taken: str = "",
        recovery: str = "",
        user_action_required: bool | None = None,
        retry_after: float | None = None,
        cause: BaseException | None = None,
        **extra: Any,
    ) -> None:
        super().__init__(problem)
        self.details = D2TErrorDetails(
            code=code or self.default_code,
            category=self.default_category,
            problem=problem,
            reason=reason,
            affected=affected,
            progress=progress,
            temporary=self.default_temporary if temporary is None else temporary,
            data_safe=data_safe,
            action_taken=action_taken,
            recovery=recovery,
            user_action_required=(
                self.default_user_action
                if user_action_required is None
                else user_action_required
            ),
            retry_after=retry_after,
            extra=extra,
        )
        if cause is not None:
            self.__cause__ = cause

    @property
    def code(self) -> str:
        return self.details.code

    @property
    def temporary(self) -> bool:
        return self.details.temporary


class ConfigurationError(D2TError):
    default_code = "D2T-1000"
    default_category = "Configuration error"
    default_user_action = True


class GoogleAuthError(D2TError):
    default_code = "D2T-2000"
    default_category = "Google authentication error"
    default_user_action = True


class GoogleDriveAPIError(D2TError):
    default_code = "D2T-2100"
    default_category = "Google Drive API error"


class GoogleRateLimitError(GoogleDriveAPIError):
    default_code = "D2T-2101"
    default_category = "Google Drive rate limit"
    default_temporary = True


class GooglePermissionError(GoogleDriveAPIError):
    default_code = "D2T-2103"
    default_category = "Google Drive permission error"
    default_temporary = False
    default_user_action = True


class GoogleNotFoundError(GoogleDriveAPIError):
    default_code = "D2T-2104"
    default_category = "Google Drive file not found"
    default_temporary = False


class TelegramAuthError(D2TError):
    default_code = "D2T-3000"
    default_category = "Telegram authentication error"
    default_user_action = True


class TelegramUploadError(D2TError):
    default_code = "D2T-3100"
    default_category = "Telegram upload error"
    default_temporary = True


class TelegramRateLimitError(D2TError):
    default_code = "D2T-3200"
    default_category = "Telegram rate limit"
    default_temporary = True


class NetworkError(D2TError):
    default_code = "D2T-4000"
    default_category = "Network error"
    default_temporary = True


class DiskError(D2TError):
    default_code = "D2T-5000"
    default_category = "Disk or filesystem error"
    default_user_action = True


class DatabaseError(D2TError):
    default_code = "D2T-6000"
    default_category = "Database error"


class IntegrityError(D2TError):
    default_code = "D2T-7000"
    default_category = "File integrity error"
    default_data_safe = True


class CleanupError(D2TError):
    default_code = "D2T-8000"
    default_category = "Cleanup error"
    default_user_action = True


class InternalError(D2TError):
    default_code = "D2T-9000"
    default_category = "Unexpected internal error"


def classify_exception(exc: BaseException, *, affected: str = "") -> D2TError:
    """Convert any unexpected exception into a structured D2TError."""
    if isinstance(exc, D2TError):
        if affected and not exc.details.affected:
            exc.details.affected = affected
        return exc

    msg = str(exc).strip() or exc.__class__.__name__
    lower = msg.lower()

    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
            return DiskError(
                "Disk space is exhausted.",
                code="D2T-5001",
                reason=msg,
                affected=affected,
                recovery="Free up disk space or lower max_temp_storage_gb, then resume.",
                cause=exc,
            )
        if isinstance(exc, PermissionError):
            return DiskError(
                "Filesystem permission denied or file is locked.",
                code="D2T-5002",
                reason=msg,
                affected=affected,
                recovery="Close applications locking the file and check directory permissions.",
                cause=exc,
            )
        if "ssl" in lower or "certificate" in lower or "tls" in lower:
            return NetworkError(
                "TLS/SSL connection verification failed.",
                code="D2T-4003",
                reason=msg,
                affected=affected,
                temporary=False,
                user_action_required=True,
                recovery="Check system clock, proxy settings, and CA certificates.",
                cause=exc,
            )
        if "dns" in lower or "name or service" in lower or "getaddrinfo" in lower:
            return NetworkError(
                "DNS resolution failed.",
                code="D2T-4002",
                reason=msg,
                affected=affected,
                recovery="Verify internet connectivity and DNS configuration.",
                cause=exc,
            )
        return NetworkError(
            "Network connection was interrupted.",
            code="D2T-4001",
            reason=msg,
            affected=affected,
            recovery="Check internet connectivity; transfer will retry automatically.",
            cause=exc,
        )

    return InternalError(
        f"Unexpected error: {msg}",
        code="D2T-9000",
        reason=exc.__class__.__name__,
        affected=affected,
        recovery="Check logs/debug.log or run with --debug for full details.",
        cause=exc,
    )
