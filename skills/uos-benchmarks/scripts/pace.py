"""Weekly quota pacing."""

from datetime import datetime, timezone


WEEKLY_MOVE_PCT = 90.0


def daily_share(weekly_pct, resets_at, now):
    """Return (percentage points per day, five-hour windows left) for two datetimes."""
    if type(weekly_pct) not in (int, float) or not 0 <= weekly_pct <= 100:
        return None
    if not isinstance(resets_at, datetime) or not isinstance(now, datetime):
        return None
    if resets_at.utcoffset() is None or now.utcoffset() is None:
        return None
    seconds = (resets_at.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()
    if seconds <= 0:
        return None
    return max(0, WEEKLY_MOVE_PCT - weekly_pct) * 86400 / seconds, seconds / 18000
