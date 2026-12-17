class EngineError(Exception):
    """Base class. ``retryable`` tells the service whether trying again can help."""
    retryable = False

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class NetworkError(EngineError):
    retryable = True


class RateLimitError(EngineError):
    retryable = True


class ServerError(EngineError):
    retryable = True


class AuthError(EngineError):
    """Bad/missing API key or permission: retrying is pointless."""


class BadResponseError(EngineError):
    retryable = True


class Cancelled(EngineError):
    """The text this request was for is gone (region changed / paused): stop, do not retry, do not count as a failure."""


class UnsupportedLanguageError(EngineError):
    """The service does not offer this language pair (e.g. Persian): retrying cannot help."""


class QuotaError(EngineError):
    """The account quota is used up (DeepL 456): retrying cannot help until the quota resets."""
