"""Kahoot-style speed scoring shared by solo play and the live arena."""

import math

MIN_TIME_LIMIT = 7
MAX_TIME_LIMIT = 120
MIN_TIME_LIMIT_MESSAGE = "Минимальное время на вопрос — 7 секунд."


def clamp_time_limit(value, default=20):
    """Normalize a question time limit to [MIN_TIME_LIMIT, MAX_TIME_LIMIT] seconds."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        seconds = default
    return max(MIN_TIME_LIMIT, min(MAX_TIME_LIMIT, seconds))


# Solo play: client-side auto-advance delay after an answer, plus a grace period for
# page load / network latency. Used when checking claimed times against server time.
AUTO_ADVANCE_MS = 350
PLAY_GRACE_MS = 3000


def parse_elapsed_ms(raw, time_limit_seconds):
    """Read a client-reported elapsed time safely.

    Returns None when the value is missing or invalid (the caller then assumes the
    whole time limit was used), otherwise the value clamped to [0, limit] ms.
    """
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return max(0, min(int(time_limit_seconds) * 1000, int(value)))


def calculate_credited_score(max_points, time_limit_seconds, elapsed_ms):
    """Score for an answer that counts as in time: 100% at 0 ms down to a 50% floor.

    Unlike calculate_speed_score, reaching the limit gives the 50% minimum, not 0.
    Used when the elapsed time was assumed or raised by the server.
    """
    limit_ms = int(time_limit_seconds) * 1000
    if limit_ms <= 0 or max_points <= 0:
        return 0
    elapsed_ms = max(0, min(limit_ms, elapsed_ms))
    return int(round(max_points * (1 - 0.5 * (elapsed_ms / limit_ms))))


def apply_server_time_budget(items, server_elapsed_ms):
    """Make claimed answer times consistent with the real time measured by the server.

    ``items`` is a list of dicts with ``limit_ms``, ``claimed_ms`` and ``answered``.
    Returns the credited elapsed ms for each item (same order).

    Wall-clock time since the quiz page was served must be spent somewhere: on
    unanswered questions (at most their full limit), on the auto-advance delays and a
    small grace period, and otherwise on the answered questions. If the claimed times
    of answered questions add up to less than that, the shortfall is added back to
    them in proportion to their remaining bonus, so the total speed bonus can never
    exceed what the real elapsed time allows. Without a server start time (no GET,
    expired or replayed session) no speed bonus is possible at all.
    """
    credited = [item["claimed_ms"] for item in items]
    answered = [i for i, item in enumerate(items) if item["answered"]]
    if server_elapsed_ms is None:
        for i in answered:
            credited[i] = items[i]["limit_ms"]
        return credited

    unanswered_budget = sum(item["limit_ms"] for item in items if not item["answered"])
    overhead = PLAY_GRACE_MS + AUTO_ADVANCE_MS * len(answered)
    required_ms = server_elapsed_ms - unanswered_budget - overhead
    deficit = required_ms - sum(items[i]["claimed_ms"] for i in answered)
    if deficit <= 0:
        return credited

    headroom = {i: items[i]["limit_ms"] - items[i]["claimed_ms"] for i in answered}
    total_headroom = sum(headroom.values())
    if deficit >= total_headroom:
        for i in answered:
            credited[i] = items[i]["limit_ms"]
        return credited
    for i in answered:
        extra = math.ceil(deficit * headroom[i] / total_headroom)
        credited[i] = min(items[i]["limit_ms"], items[i]["claimed_ms"] + extra)
    return credited


def calculate_speed_score(max_points, time_limit_seconds, elapsed_ms):
    """Linear millisecond decay from 100% of max_points (0 ms) to 50% (time limit).

    An answer at or after the time limit earns 0. Example for 1000 points / 20 s:
    0 s -> 1000, 10 s -> 750, 19 s -> 525, 20 s (expired) -> 0.
    """
    limit_ms = int(time_limit_seconds) * 1000
    if limit_ms <= 0 or max_points <= 0:
        return 0
    if elapsed_ms >= limit_ms:
        return 0
    elapsed_ms = max(0, elapsed_ms)
    return int(round(max_points * (1 - 0.5 * (elapsed_ms / limit_ms))))
