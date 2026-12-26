"""Shared transport types for Pulse feed adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Mapping, Protocol


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


Transport = Callable[[str, dict[str, str], bytes | None], HttpResponse]


class FeedError(RuntimeError):
    """A feed failed in a way that must not replace the previous revision."""


class RateLimited(FeedError):
    def __init__(self, retry_after: float, message: str = "rate limited") -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AccessDenied(FeedError):
    """The provider refused the credential or the request."""


class AdapterInactive(FeedError):
    """The adapter cannot run: missing credential, denial, or invalid contract."""


class ResultsAdapter(Protocol):
    key: str

    def active(self) -> bool: ...
