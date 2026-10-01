from enum import StrEnum

class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class LicenseStatus(StrEnum):
    COMMERCIAL_OK = "commercial_ok"
    REVIEW = "review"
    NONCOMMERCIAL = "noncommercial"
    UNKNOWN = "unknown"
