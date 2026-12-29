import asyncio

import httpx

from freefall.providers import _http
from freefall.providers.base import Message
from freefall.providers.openai_compatible import OpenAICompatibleProvider


def collect(monkeypatch, body: str) -> list[str]:
    async def stream():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    return asyncio.run(stream())


def test_multiline_event_keeps_nested_data_and_ignores_comments(monkeypatch):
    body = (
        "event: message\r\n"
        'data: {"choices": [\r\n'
        ": keepalive\r\n"
        'data: {"delta": {"content": "hello"}}\r\n'
        "data:]}\r\n\r\n"
        "data: [DONE]\r\n\r\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\r\n\r\n'
    )
    assert collect(monkeypatch, body) == ["hello"]


def test_blank_line_discards_incomplete_event_and_eof_keeps_last_event(monkeypatch):
    body = 'data: {"choices":\n\ndata: {"choices":\ndata: [{"delta": {"content": "last"}}]}'
    assert collect(monkeypatch, body) == ["last"]


def test_single_line_events_without_blank_separators(monkeypatch):
    body = (
        'data: {"choices": [{"delta": {"content": "one"}}]}\n'
        'data: {"choices": [{"delta": {"content": "two"}}]}\n'
        "data: [DONE]\n"
    )
    assert collect(monkeypatch, body) == ["one", "two"]


def test_bad_line_does_not_hide_next_complete_object(monkeypatch):
    body = 'data: not-json\ndata: {"choices": [{"delta": {"content": "ok"}}]}\n\n'
    assert collect(monkeypatch, body) == ["ok"]


def test_openai_compatible_retries_once_on_pre_token_upstream_stream_interrupted(monkeypatch):
    import pytest
    from freefall.providers import openai_compatible
    from freefall.providers.base import ProviderError

    monkeypatch.setattr(openai_compatible, "_TRANSIENT_RETRY_DELAY_S", 0.0)
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, text='data: {"error": {"message": "upstream stream interrupted"}}\n\n')
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "click 10 20"}}]}\n\ndata: [DONE]\n')

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            return [s async for s in provider.stream([Message("user", "hello")])]

    assert asyncio.run(run()) == ["click 10 20"]
    assert calls == 2

    # Once any token is yielded, stream interruption must NOT retry (prevents duplicate action dispatch).
    calls2 = 0

    def partial_handler(_):
        nonlocal calls2
        calls2 += 1
        return httpx.Response(
            200,
            text=(
                'data: {"choices": [{"delta": {"content": "click 10 20\\n"}}]}\n\n'
                'data: {"error": {"message": "upstream stream interrupted"}}\n\n'
            ),
        )

    async def run_partial():
        transport = httpx.MockTransport(partial_handler)
        async with httpx.AsyncClient(transport=transport) as client:
            monkeypatch.setattr(_http, "client", lambda base_url: client)
            provider = OpenAICompatibleProvider("test", None, "https://example.invalid")
            out = []
            async for s in provider.stream([Message("user", "hello")]):
                out.append(s)
            return out

    with pytest.raises(ProviderError, match="upstream stream interrupted"):
        asyncio.run(run_partial())
    assert calls2 == 1
