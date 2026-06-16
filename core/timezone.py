"""
Timezone utility - All times in MoCobe use China Standard Time (UTC+8).
"""
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))


def now() -> datetime:
    """Get current time in UTC+8."""
    return datetime.now(CST)


def now_ts() -> float:
    """Get current timestamp (seconds since epoch) in UTC+8 context."""
    return now().timestamp()


def format_time(ts: float = None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """Format a timestamp to UTC+8 string."""
    if ts is None:
        return now().strftime(fmt)
    dt = datetime.fromtimestamp(ts, tz=CST)
    return dt.strftime(fmt)


def today_start_ts() -> float:
    """Get today's start timestamp (00:00:00 UTC+8)."""
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    return today.timestamp()
