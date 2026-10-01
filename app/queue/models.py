from dataclasses import dataclass
from typing import Any

@dataclass
class Job:
    id: str
    type: str
    priority: int
    payload: dict[str, Any]
    attempts: int = 0
    max_attempts: int = 3
