import os
from fastapi import Header, HTTPException

def require_api_key(x_api_key: str|None = Header(default=None)):
    expected=os.getenv('ACE_API_KEY')
    if not expected:
        raise HTTPException(status_code=503,detail='API authentication is not configured')
    if x_api_key != expected:
        raise HTTPException(status_code=401,detail='Invalid API key')
    return True
