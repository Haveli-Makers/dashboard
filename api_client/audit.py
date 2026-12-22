from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional, Tuple

AUDIT_LOG_HEADER = "X-Audit-Log"
USER_EMAIL_HEADER = "X-User-Email"

_user_email: ContextVar[Optional[str]] = ContextVar("audit_user_email", default=None)
_force_log: ContextVar[bool] = ContextVar("audit_force_log", default=False)


def set_audit_user(email: Optional[str]) -> None:
    """Set the signed-in user's email, sent with every request from this context."""
    _user_email.set(email or None)


def audit_headers() -> dict:
    """Headers to merge into a request."""
    headers = {}
    user_email = _user_email.get()
    if user_email:
        headers[USER_EMAIL_HEADER] = user_email
    if _force_log.get():
        headers[AUDIT_LOG_HEADER] = "1"
    return headers


def snapshot() -> Tuple[Optional[str], bool]:
    """Capture the current audit values, to hand to a coroutine run elsewhere."""
    return _user_email.get(), _force_log.get()


def restore(values: Tuple[Optional[str], bool]) -> None:
    """Apply snapshot() values. Call it inside the coroutine's own task, so the
    values stay in that task's context and don't leak into the loop's thread."""
    user_email, force_log = values
    _user_email.set(user_email)
    _force_log.set(force_log)


@contextmanager
def audit_logged():
    """Context manager to force audit logging for all requests in this context."""
    token = _force_log.set(True)
    try:
        yield
    finally:
        _force_log.reset(token)
