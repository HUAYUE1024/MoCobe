"""
Streaming Manager - Server-Sent Events (SSE) for real-time response streaming.
"""
import json
import time
import logging
from typing import AsyncIterator

logger = logging.getLogger(__name__)


def format_sse_event(event_type: str, data: dict | str) -> str:
    """Format a Server-Sent Event."""
    if isinstance(data, dict):
        data = json.dumps(data, ensure_ascii=False)
    return f"event: {event_type}\ndata: {data}\n\n"


async def stream_to_sse(event_iterator: AsyncIterator[dict]) -> AsyncIterator[str]:
    """Convert an event iterator to SSE format."""
    async for event in event_iterator:
        event_type = event.get("type", "message")
        yield format_sse_event(event_type, event)


class StreamBuffer:
    """Buffers streamed content for efficient sending."""

    def __init__(self, flush_interval: float = 0.05):
        self.buffer = ""
        self.flush_interval = flush_interval
        self.last_flush = time.time()

    def append(self, content: str) -> str | None:
        """Append content and return flushed buffer if ready."""
        self.buffer += content
        now = time.time()
        if now - self.last_flush >= self.flush_interval:
            return self.flush()
        return None

    def flush(self) -> str:
        """Flush and return the buffer."""
        content = self.buffer
        self.buffer = ""
        self.last_flush = time.time()
        return content

    @property
    def has_content(self) -> bool:
        return bool(self.buffer)
