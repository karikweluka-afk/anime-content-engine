from abc import ABC, abstractmethod
from app.research.models import ReleaseEvent


class SourceAdapter(ABC):
    name: str

    @abstractmethod
    async def poll(self) -> list[ReleaseEvent]:
        """Return newly observed normalized events."""
        raise NotImplementedError
