import httpx


class HTTPProvider:
    def __init__(self, base_url, headers=None, timeout=60):
        self.base_url = base_url.rstrip('/')
        self.headers = headers or {}
        self.timeout = timeout

    async def request(self, method, path, **kwargs):
        headers = dict(self.headers)
        headers.update(kwargs.pop('headers', {}) or {})
        url = path if str(path).startswith(('http://', 'https://')) else f'{self.base_url}/{str(path).lstrip("/")}'
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            r = await client.request(method, url, headers=headers, **kwargs)
            r.raise_for_status()
            return r
