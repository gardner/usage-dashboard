"""Rank eligible CLI + model combinations from Meter's cached quota snapshot."""

from __future__ import annotations

import json
import math
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs

CATALOG_PATH = Path(__file__).resolve().parent / "models.json"
DEFAULT_MIN_LEFT = 10
SORT_MODES = ("quota", "pace", "tier")
TIER_RANK = {"flagship": 3, "high": 2, "standard": 1}

UNIT_SECONDS = {
    "min": 60,
    "hour": 3600,
    "day": 86400,
    "week": 7 * 86400,
    "month": 30 * 86400,
}
NAMED_PERIODS = {
    "hourly": UNIT_SECONDS["hour"],
    "daily": UNIT_SECONDS["day"],
    "weekly": UNIT_SECONDS["week"],
    "monthly": UNIT_SECONDS["month"],
}

_cache_lock = threading.Lock()
_catalog_cache: tuple[Path, int, int, list[dict]] | None = None


def load_catalog(path: Path = CATALOG_PATH) -> list[dict]:
    """Load and validate models.json, reloading automatically when the file changes."""
    global _catalog_cache
    st = path.stat()
    with _cache_lock:
        if (
            _catalog_cache is not None
            and _catalog_cache[0] == path
            and _catalog_cache[1] == st.st_mtime_ns
            and _catalog_cache[2] == st.st_size
        ):
            return _catalog_cache[3]
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Model catalog must be a JSON list")
    entries = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each catalog entry must be an object")
        entry_id = item.get("id")
        cli = item.get("cli")
        provider = item.get("provider")
        model = item.get("model")
        tier = item.get("tier")
        pool = item.get("pool")
        include_shared = item.get("includeShared", pool is None)
        if not all(isinstance(v, str) and v.strip() for v in (entry_id, cli, provider, model)):
            raise ValueError("Catalog entry missing required string fields")
        if entry_id in seen:
            raise ValueError(f"Duplicate catalog id: {entry_id}")
        if tier not in TIER_RANK:
            raise ValueError(f"Invalid tier for {entry_id}: {tier}")
        if pool is not None and (not isinstance(pool, str) or not pool.strip()):
            raise ValueError(f"Invalid pool for {entry_id}")
        if not isinstance(include_shared, bool):
            raise ValueError(f"Invalid includeShared for {entry_id}")
        seen.add(entry_id)
        entries.append(
            {
                "id": entry_id,
                "cli": cli,
                "provider": provider,
                "model": model,
                "pool": pool,
                "includeShared": include_shared,
                "tier": tier,
            }
        )
    with _cache_lock:
        _catalog_cache = (path, st.st_mtime_ns, st.st_size, entries)
    return entries


def parse_period_seconds(part: str) -> int | None:
    text = part.strip().lower()
    if text in NAMED_PERIODS:
        return NAMED_PERIODS[text]
    match = re.fullmatch(r"([1-9][0-9]*)[-\s]+(min|hour|day|week|month)s?", text)
    if match:
        return int(match[1]) * UNIT_SECONDS[match[2]]
    return None


def parse_window_name(name: str) -> tuple[int | None, str | None]:
    """Extract (duration_seconds, pool_label) from a Meter window name."""
    if " · " not in name:
        return parse_period_seconds(name), None
    parts = [p.strip() for p in name.split(" · ")]
    duration = None
    pool_parts = []
    for part in parts:
        parsed = parse_period_seconds(part)
        if parsed is not None and duration is None:
            duration = parsed
        elif part:
            pool_parts.append(part)
    return duration, (" · ".join(pool_parts) if pool_parts else None)


def window_applies(entry: dict, window_name: str) -> bool:
    provider = entry["provider"]
    _, win_pool = parse_window_name(window_name)
    # Z.AI's tool-call allowance is separate from model inference limits.
    if provider == "zai" and win_pool is not None and win_pool.casefold() == "tools":
        return False
    entry_pool = entry.get("pool")
    include_shared = entry.get("includeShared", entry_pool is None)
    if win_pool is None:
        return bool(include_shared)
    return entry_pool is not None and win_pool.casefold() == entry_pool.casefold()


def window_surplus(left: float, reset: int | None, duration: int | None, now: int) -> float | None:
    """Percentage points ahead of (>0) or behind (<0) linear burn in this window."""
    if duration is None or duration <= 0:
        return None
    if reset is None:
        time_left_pct = 100.0
    else:
        time_left_pct = min(100.0, max(0.0, ((reset - now) / duration) * 100.0))
    return round(left - time_left_pct, 1)


def _valid_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _evaluate_entry(
    entry: dict,
    source: dict | None,
    *,
    now: int,
    min_left: float,
) -> tuple[dict, float] | None:
    if not isinstance(source, dict):
        return None
    if source.get("failed") is not False or source.get("stale") is not False:
        return None
    windows = source.get("value")
    if not isinstance(windows, list) or not windows:
        return None

    matched = []
    for win in windows:
        if not isinstance(win, dict):
            return None
        name = win.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        if not window_applies(entry, name):
            continue
        left = win.get("left")
        reset = win.get("reset")
        if not _valid_number(left) or not (0 <= left <= 100):
            return None
        if reset is not None and (
            not isinstance(reset, int) or isinstance(reset, bool) or reset <= now
        ):
            return None
        if left <= 0 or left < min_left:
            return None
        duration, _ = parse_window_name(name)
        matched.append(
            {
                "name": name,
                "left": round(float(left), 1),
                "reset": reset,
                "duration": duration,
            }
        )

    if not matched:
        return None

    effective_left = min(w["left"] for w in matched)
    limiting = [w for w in matched if w["left"] == effective_left]
    limiting_resets = [w["reset"] for w in limiting if w["reset"] is not None]
    limiting_reset = max(limiting_resets) if limiting_resets else None

    timed = [w for w in matched if w["duration"] is not None]
    if timed:
        max_duration = max(w["duration"] for w in timed)
        longest = [w for w in timed if w["duration"] == max_duration]
        long_left = min(w["left"] for w in longest)
        surpluses = [
            s
            for w in longest
            if (s := window_surplus(w["left"], w["reset"], w["duration"], now)) is not None
        ]
        pace = min(surpluses) if surpluses else None
    else:
        long_left = effective_left
        pace = None

    item = {
        "id": entry["id"],
        "cli": entry["cli"],
        "provider": entry["provider"],
        "model": entry["model"],
        "pool": entry["pool"],
        "tier": entry["tier"],
        "left": effective_left,
        "pace": pace,
        "reset": limiting_reset,
        "windows": [
            {"name": w["name"], "left": w["left"], "reset": w["reset"]} for w in matched
        ],
    }
    return item, long_left


def rank_quotas(
    quotas_snapshot: dict,
    *,
    catalog: list[dict] | None = None,
    by: str = "quota",
    min_left: float = DEFAULT_MIN_LEFT,
    now: int | None = None,
) -> dict:
    """Return a flat ranked list of eligible CLI + model combinations."""
    if by not in SORT_MODES:
        raise ValueError(f"by must be one of: {', '.join(SORT_MODES)}")
    if not _valid_number(min_left) or not (0 <= min_left <= 100):
        raise ValueError("min_left must be a number between 0 and 100")

    entries = load_catalog() if catalog is None else catalog
    at = int(time.time()) if now is None else now
    pending = list(quotas_snapshot.get("pending") or [])
    pending_set = set(pending)
    sources = quotas_snapshot.get("sources") or {}

    candidates = []
    for index, entry in enumerate(entries):
        provider = entry["provider"]
        if provider in pending_set:
            continue
        evaluated = _evaluate_entry(entry, sources.get(provider), now=at, min_left=min_left)
        if evaluated is not None:
            item, long_left = evaluated
            candidates.append((index, item, long_left))

    def sort_key(row: tuple[int, dict, float]):
        index, item, long_left = row
        tier_val = TIER_RANK[item["tier"]]
        pace = item["pace"]
        has_pace = pace is not None
        pace_val = pace if has_pace else 0.0
        reset = item["reset"]
        reset_order = (0, reset) if reset is not None else (1, 0)

        if by == "pace":
            return (
                0 if has_pace else 1,
                -pace_val,
                -item["left"],
                -tier_val,
                reset_order,
                index,
            )
        if by == "tier":
            return (
                -tier_val,
                -item["left"],
                -long_left,
                0 if has_pace else 1,
                -pace_val,
                reset_order,
                index,
            )
        # Default: pure remaining quota
        return (
            -item["left"],
            -long_left,
            -tier_val,
            reset_order,
            index,
        )

    candidates.sort(key=sort_key)
    ranked = [{"rank": pos, **item} for pos, (_, item, _) in enumerate(candidates, start=1)]
    clean_min_left = int(min_left) if float(min_left).is_integer() else round(float(min_left), 1)
    return {
        "by": by,
        "minLeft": clean_min_left,
        "started": quotas_snapshot.get("started", 0),
        "pending": pending,
        "ranked": ranked,
    }


def parse_rank_query(query: str) -> tuple[str, float]:
    """Parse and validate GET query parameters for /api/rank."""
    params = parse_qs(query, keep_blank_values=True)
    unknown = sorted(set(params) - {"by", "min_left"})
    if unknown:
        raise ValueError(
            f"Unsupported query parameter: {', '.join(unknown)}. "
            f"Use by={'|'.join(SORT_MODES)} and min_left=0..100"
        )
    by = "quota"
    if "by" in params:
        values = params["by"]
        if len(values) != 1 or values[0] not in SORT_MODES:
            raise ValueError(f"by must be one of: {', '.join(SORT_MODES)}")
        by = values[0]
    min_left: float = DEFAULT_MIN_LEFT
    if "min_left" in params:
        values = params["min_left"]
        if len(values) != 1 or not values[0].strip():
            raise ValueError("min_left must be a number between 0 and 100")
        try:
            min_left = float(values[0])
        except ValueError:
            raise ValueError("min_left must be a number between 0 and 100") from None
        if not math.isfinite(min_left) or not (0 <= min_left <= 100):
            raise ValueError("min_left must be a number between 0 and 100")
    return by, min_left
