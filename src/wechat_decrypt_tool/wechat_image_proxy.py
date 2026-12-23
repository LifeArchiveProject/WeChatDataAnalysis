import asyncio
import html
import re

import httpx
from fastapi import HTTPException, Response

from .media_helpers import _detect_image_media_type

_IMAGE_HOST = re.compile(rb"(?:[a-z0-9-]+\.)+(?:qpic|qlogo)\.cn")
_MAX_ARTICLE_BYTES = 4 * 1024 * 1024
_MAX_IMAGE_BYTES = 25 * 1024 * 1024
_MAX_REDIRECTS = 3


def _target(url: httpx.URL, *, article: bool) -> httpx.URL:
    # Use the transport's parsed authority so validation and dispatch cannot disagree.
    allowed = url.raw_host == b"mp.weixin.qq.com" if article else _IMAGE_HOST.fullmatch(url.raw_host)
    if not allowed or url.scheme not in {"http", "https"} or url.userinfo or url.port is not None:
        raise HTTPException(status_code=400, detail="Invalid URL")
    return url.copy_with(scheme="https", fragment=None)


async def _download(client: httpx.AsyncClient, url: httpx.URL, *, article: bool) -> bytes:
    limit = _MAX_ARTICLE_BYTES if article else _MAX_IMAGE_BYTES
    for _ in range(_MAX_REDIRECTS + 1):
        target = _target(url, article=article)
        async with client.stream("GET", target, follow_redirects=False) as response:
            if response.next_request is not None:
                url = response.next_request.url
                continue
            response.raise_for_status()
            # Match the byte limit to the returned data without expanding compressed input.
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise HTTPException(status_code=502, detail="Unexpected content encoding")
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > limit:
                    raise HTTPException(status_code=502, detail="Response too large")
                body.extend(chunk)
            return bytes(body)
    raise HTTPException(status_code=502, detail="Too many redirects")


def _cover_url(page: bytes) -> httpx.URL:
    for match in re.finditer(rb'''["'](https?://[^"']+)["']''', page):
        if re.search(rb"mmbiz_[a-zA-Z]", match[1]):
            return httpx.URL(html.unescape(match[1].decode("utf-8")))
    raise HTTPException(status_code=404, detail="未在 HTML 中找到图片 URL")


async def proxy_wechat_image(url: str, *, article: bool) -> Response:
    headers = {"User-Agent": "Mozilla/5.0 AppleWebKit/537.36", "Accept-Encoding": "identity"}
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=10, headers=headers) as client:
            return await _image_response(client, httpx.URL(url.strip()), article=article)
    except httpx.InvalidURL:
        raise HTTPException(status_code=400, detail="Invalid URL") from None
    except (httpx.HTTPError, TimeoutError, UnicodeError):
        if article:
            raise HTTPException(status_code=404, detail="无法获取文章封面") from None
        raise HTTPException(status_code=500, detail="无法获取图片") from None


async def _image_response(client: httpx.AsyncClient, target: httpx.URL, *, article: bool) -> Response:
    if article:
        page = await _download(client, target, article=True)
        target = _cover_url(page)
    image = await _download(client, target, article=False)
    media_type = _detect_image_media_type(image[:32])
    if not media_type.startswith("image/"):
        raise HTTPException(status_code=502, detail="Invalid image")
    return Response(image, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})
