import asyncio
from typing import Optional

import httpx


class HttpClient:
    def __init__(self, timeout: float = 15.0, retries: int = 3):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": "follow-up-digest-bot/1.0"},
            follow_redirects=True,
        )
        self._retries = retries

    async def get_text(self, url: str) -> str:
        backoff = 0.8
        last_error: Optional[Exception] = None
        for _ in range(self._retries):
            try:
                resp = await self._client.get(url)
                if resp.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"retryable status {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                resp.raise_for_status()
                return resp.text
            except Exception as exc:
                last_error = exc
                await asyncio.sleep(backoff)
                backoff *= 2
        raise RuntimeError(f"HTTP GET failed for {url}: {last_error}")

    async def get_json(self, url: str, params: dict) -> dict:
        backoff = 0.8
        last_error: Optional[Exception] = None
        for _ in range(self._retries):
            try:
                resp = await self._client.get(url, params=params)
                if resp.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"retryable status {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                last_error = exc
                await asyncio.sleep(backoff)
                backoff *= 2
        raise RuntimeError(f"HTTP GET failed for {url}: {last_error}")

    async def close(self) -> None:
        await self._client.aclose()
