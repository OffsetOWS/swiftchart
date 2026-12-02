import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import runpy

import pytest
from starlette.requests import Request
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.middleware.rate_limit import InMemoryRateLimitMiddleware
from app.services.telegram_runtime import ensure_polling,polling_startup
from scripts.render_proxy_trust import render


def test_rate_limiter_ignores_client_supplied_forwarded_headers():
    request=Request({'type':'http','client':('203.0.113.8',123), 'headers':[(b'x-forwarded-for',b'forged'),(b'x-vercel-forwarded-for',b'forged')]})
    assert InMemoryRateLimitMiddleware._client_ip(request)=='203.0.113.8'


@pytest.mark.parametrize('peer,expected',[('127.0.0.1','203.0.113.8'),('203.0.113.9','203.0.113.9')])
def test_uvicorn_trusts_only_actual_nginx_hop(peer,expected):
    captured=[]
    async def app(scope,receive,send):captured.append(scope['client'][0])
    proxy=ProxyHeadersMiddleware(app,trusted_hosts=['127.0.0.1'])
    scope={'type':'http','scheme':'http','client':(peer,123),'headers':[(b'x-forwarded-for',b'203.0.113.8')]}
    asyncio.run(proxy(scope,None,None));assert captured==[expected]


@pytest.mark.parametrize('value',['0.0.0.0/0','::/0','127.0.0.1','10.0.0.1','8.8.8.0/24',''])
def test_proxy_trust_rejects_unverified_broad_or_missing_sources(value):
    with pytest.raises(ValueError):render(value,require_vercel=True)


def test_proxy_trust_renders_only_explicit_public_hosts():
    assert render('8.8.8.8/32',True).endswith('set_real_ip_from 8.8.8.8/32;\n')


@pytest.mark.parametrize('kind,key',[('signals','TELEGRAM_DELIVERY_MODE'),('agent','TRADING_AGENT_TELEGRAM_DELIVERY_MODE')])
def test_exactly_one_bot_delivery_mode(monkeypatch,kind,key):
    monkeypatch.setenv(key,'webhook')
    with pytest.raises(RuntimeError):ensure_polling(kind)
    monkeypatch.setenv(key,'polling');ensure_polling(kind)


def test_polling_removes_webhook_before_serving_updates():
    bot=SimpleNamespace(delete_webhook=AsyncMock(),get_webhook_info=AsyncMock(return_value=SimpleNamespace(url='')))
    asyncio.run(polling_startup(SimpleNamespace(bot=bot),'signals'))
    bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)


def test_conflicting_webhook_fails_startup():
    bot=SimpleNamespace(delete_webhook=AsyncMock(),get_webhook_info=AsyncMock(return_value=SimpleNamespace(url='https://old.example')))
    with pytest.raises(RuntimeError):asyncio.run(polling_startup(SimpleNamespace(bot=bot),'agent'))


def test_retired_webhook_entry_cannot_start():
    with pytest.raises(RuntimeError,match='Webhook mode is disabled'):runpy.run_module('bot.webhook')
