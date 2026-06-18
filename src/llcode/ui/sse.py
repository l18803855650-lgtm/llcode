"""SSE (Server-Sent Events) 广播器。

让前端通过 EventSource 实时收到:
  - token:     流式输出 token
  - reasoning: 思考过程 token
  - phase:     当前阶段
  - dag:       子任务状态变更
  - done:      完成信号
  - error:     异常
  - context:   上下文 token 数

用法:
  broker = SSEBroker()
  
  # 服务端 SSE 端点
  @app.get("/api/v1/chat/stream/<client_id>")
  def stream(client_id):
      def gen():
          for event in broker.subscribe(client_id, timeout=300):
              yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
      return Response(gen(), mimetype="text/event-stream")
  
  # MainAgent 流式回调推入 broker
  broker.publish(client_id, "token", {"text": "Hello"})
  broker.publish(client_id, "done", {"reply": "..."})
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

# 默认 SSE 超时 (秒)
_DEFAULT_TIMEOUT = 300

# 心跳间隔 (秒)
_HEARTBEAT_INTERVAL = 15


class SSEBroker:
    """SSE 事件广播器，支持多客户端。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._queues: dict[str, queue.Queue] = {}

    def register(self, client_id: str) -> queue.Queue:
        """注册一个客户端，返回消息队列。"""
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._queues[client_id] = q
        return q

    def unregister(self, client_id: str) -> None:
        """取消注册，关闭队列。"""
        with self._lock:
            self._queues.pop(client_id, None)

    def publish(self, client_id: str, event_type: str, data: dict[str, Any]) -> None:
        """向指定客户端推送事件。"""
        with self._lock:
            q = self._queues.get(client_id)
        if q is not None:
            try:
                q.put_nowait({"type": event_type, "data": data})
            except queue.Full:
                logger.debug(f"SSE 队列满 ({client_id}), 丢弃事件: {event_type}")

    def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        """向所有客户端广播事件。"""
        with self._lock:
            clients = list(self._queues.keys())
        for cid in clients:
            self.publish(cid, event_type, data)

    def subscribe(self, client_id: str, timeout: float = _DEFAULT_TIMEOUT):
        """生成器: 产出事件流，供 Flask Response 使用。

        先注册队列，再返回生成器，避免懒执行导致的注册时序问题。
        """
        q = self.register(client_id)
        return self._event_stream(q, client_id, timeout)

    def _event_stream(self, q: queue.Queue, client_id: str, timeout: float):
        """内部生成器。"""
        try:
            deadline = time.monotonic() + timeout
            last_heartbeat = time.monotonic()
            while time.monotonic() < deadline:
                try:
                    event = q.get(timeout=_HEARTBEAT_INTERVAL)
                    yield event
                    last_heartbeat = time.monotonic()
                except queue.Empty:
                    # 心跳
                    if time.monotonic() - last_heartbeat >= _HEARTBEAT_INTERVAL:
                        yield {"type": "heartbeat", "data": {}}
                        last_heartbeat = time.monotonic()
        except GeneratorExit:
            pass
        finally:
            self.unregister(client_id)

    def is_connected(self, client_id: str) -> bool:
        with self._lock:
            return client_id in self._queues


# 全局单例
_broker: SSEBroker | None = None
_broker_lock = threading.Lock()


def get_broker() -> SSEBroker:
    """获取全局 SSE 广播器单例。"""
    global _broker
    if _broker is None:
        with _broker_lock:
            if _broker is None:
                _broker = SSEBroker()
    return _broker


def sse_event(event_type: str, data: dict[str, Any]) -> str:
    """格式化 SSE 事件字符串。"""
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"