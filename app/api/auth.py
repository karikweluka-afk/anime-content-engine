import hmac
import os
from fastapi import Header, HTTPException


def require_api_key(x_api_key: str | None = Header(default=None)):
    expected = os.getenv("ACE_API_KEY")
    if not expected:
        raise HTTPException(status_code=503, detail="API authentication is not configured")
    supplied = (x_api_key or "").encode("utf-8")
    configured = expected.encode("utf-8")
    if not hmac.compare_digest(supplied, configured):
        raise HTTPException(status_code=401, detail="Invalid API key")
    return True
