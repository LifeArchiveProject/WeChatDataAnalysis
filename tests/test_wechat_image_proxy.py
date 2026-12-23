import asyncio
from io import BytesIO

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from PIL import Image

from wechat_decrypt_tool.routers import biz, sns
from wechat_decrypt_tool.wechat_image_proxy import _image_response

with BytesIO() as stream:
    Image.new("RGB", (1, 1)).save(stream, format="PNG")
    PNG = stream.getvalue()


@pytest.mark.parametrize('route', ['/api/biz/proxy_image', '/api/sns/article_thumb'])
@pytest.mark.parametrize('url', [
    'file:///nonexistent-synthetic-image', 'http://127.0.0.1/', 'https://[::1]/',
    'https://other.invalid/', 'https://wx.qlogo.cn.invalid/', 'https://mp.weixin.qq.com.invalid/',
    'https://user@wx.qlogo.cn/', 'https://user@mp.weixin.qq.com/',
    'https://wx.qlogo.cn:8443/', 'https://mp.weixin.qq.com:8443/',
])
def test_rejects_untrusted_image_and_article_sources(route, url):
    app = FastAPI()
    app.include_router(biz.router)
    app.include_router(sns.router)
    with TestClient(app) as client:
        assert client.get(route, params={'url': url}).status_code == 400


@pytest.fixture
def upstream():
    app = FastAPI()
    requests = []

    @app.middleware('http')
    async def record(request: Request, call_next):
        requests.append(str(request.url))
        return await call_next(request)

    @app.get('/article')
    async def article():
        return Response('<img src="http://mmbiz.qpic.cn/mmbiz_png?a=1&amp;b=2">')

    @app.get('/mmbiz_png')
    async def cover():
        return RedirectResponse('https://wx.qlogo.cn/image')

    @app.get('/image')
    async def image():
        return Response(PNG, media_type='application/octet-stream')

    @app.get('/untrusted')
    async def untrusted():
        return Response('<img src="https://other.invalid/mmbiz_png">')

    @app.get('/redirect')
    async def redirect():
        return RedirectResponse('https://other.invalid/image')

    @app.get('/loop')
    async def loop():
        return RedirectResponse('/loop')

    @app.get('/html')
    async def not_an_image():
        return Response('<html></html>', media_type='image/png')

    @app.get('/large')
    async def oversized():
        return Response(b'x' * (4 * 1024 * 1024 + 1))

    async def fetch(url: str, article: bool):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
            return await _image_response(client, httpx.URL(url), article=article)

    return fetch, requests


def test_article_and_redirects_deliver_only_the_raster_image(upstream):
    fetch, requests = upstream
    response = asyncio.run(fetch('http://mp.weixin.qq.com/article', True))
    assert requests == ['https://mp.weixin.qq.com/article', 'https://mmbiz.qpic.cn/mmbiz_png?a=1&b=2',
                        'https://wx.qlogo.cn/image']
    assert response.body == PNG
    assert response.headers['content-type'] == 'image/png'
    assert response.headers['x-content-type-options'] == 'nosniff'


@pytest.mark.parametrize('url,article,status,visits', [
    ('https://mp.weixin.qq.com/untrusted', True, 400, 1),
    ('https://wx.qlogo.cn/redirect', False, 400, 1),
    ('https://mp.weixin.qq.com/redirect', True, 400, 1),
    ('https://mp.weixin.qq.com/image', False, 400, 0),
    ('https://wx.qlogo.cn/article', True, 400, 0),
    ('https://wx.qlogo.cn/loop', False, 502, 4),
    ('https://wx.qlogo.cn/html', False, 502, 1),
    ('https://mp.weixin.qq.com/large', True, 502, 1),
])
def test_untrusted_hops_and_invalid_content_are_never_forwarded(upstream, url, article, status, visits):
    fetch, requests = upstream
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(fetch(url, article))
    assert rejected.value.status_code == status
    assert requests == [url] * visits
