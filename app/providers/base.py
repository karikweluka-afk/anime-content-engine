from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

@dataclass
class ProviderResult:
    output: Any
    usage: float = 0.0
    reset_at: str | None = None
    metadata: dict | None = None

class ProviderError(Exception):
    def __init__(self, message, *, retryable=True, reset_at=None, consumed=False, cooldown_seconds=None):
        super().__init__(message)
        self.retryable = retryable
        self.reset_at = reset_at
        self.consumed = consumed
        self.cooldown_seconds = cooldown_seconds

class ProviderAdapter(ABC):
    provider_id: str
    @abstractmethod
    async def execute(self, capability: str, payload: dict) -> ProviderResult:
        raise NotImplementedError

Provider = ProviderAdapter
