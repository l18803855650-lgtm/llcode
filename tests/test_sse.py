"""Tests for llcode.ui.sse — SSE 广播器。"""
from __future__ import annotations

import json

from llcode.ui.sse import SSEBroker, get_broker, sse_event


def test_register_and_unregister():
    broker = SSEBroker()
    q = broker.register("test-1")
    assert q is not None
    assert broker.is_connected("test-1") is True
    broker.unregister("test-1")
    assert broker.is_connected("test-1") is False


def test_publish_and_receive_via_queue():
    broker = SSEBroker()
    q = broker.register("test-2")
    broker.publish("test-2", "token", {"text": "hello"})
    event = q.get(timeout=1)
    assert event["type"] == "token"
    assert event["data"]["text"] == "hello"


def test_multiple_events():
    broker = SSEBroker()
    q = broker.register("test-3")
    broker.publish("test-3", "token", {"text": "a"})
    broker.publish("test-3", "reasoning", {"text": "think"})
    broker.publish("test-3", "done", {"reply": "done"})

    e1 = q.get(timeout=1)
    assert e1["type"] == "token"
    e2 = q.get(timeout=1)
    assert e2["type"] == "reasoning"
    e3 = q.get(timeout=1)
    assert e3["type"] == "done"


def test_broadcast():
    broker = SSEBroker()
    q1 = broker.register("b1")
    q2 = broker.register("b2")
    broker.broadcast("token", {"text": "broadcast"})

    e1 = q1.get(timeout=1)
    e2 = q2.get(timeout=1)
    assert e1["type"] == "token"
    assert e2["type"] == "token"


def test_publish_to_unregistered():
    broker = SSEBroker()
    broker.publish("nonexistent", "token", {"text": "hi"})


def test_sse_event_format():
    result = sse_event("token", {"text": "hello"})
    assert "event: token" in result
    assert "hello" in result
    lines = result.strip().split("\n")
    assert len(lines) == 2
    assert lines[0] == "event: token"
    data_line = lines[1]
    assert data_line.startswith("data: ")
    payload = json.loads(data_line[6:])
    assert payload["text"] == "hello"


def test_get_broker_singleton():
    b1 = get_broker()
    b2 = get_broker()
    assert b1 is b2