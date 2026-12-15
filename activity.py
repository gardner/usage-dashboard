"""Read local usage counters only. Discard message contents and project identifiers."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NZ = ZoneInfo("Pacific/Auckland")
PROVIDERS = ("codex", "claude", "agy", "alibaba", "zai")
ROUTES = {
    "alibaba-token-plan": "alibaba",
    "firmstead-token-plan": "alibaba",
    "zai-coding-plan": "zai",
    "zai": "zai",
}


def day(ts):
    if isinstance(ts, str):
        return datetime.fromisoformat(ts).astimezone(NZ).date().isoformat()
    return datetime.fromtimestamp(ts, NZ).date().isoformat()


def blank():
    return {"input": 0, "cache": 0, "output": 0, "calls": 0, "steps": 0}


def amount(value):
    return max(0, int(value or 0))


def add(row, incoming, cached, outgoing):
    row["cache"] += cached
    row["input"] += incoming
    row["output"] += outgoing
    row["calls"] += 1


def session_rows(path, kind):
    """Codex counters are cumulative. Claude often repeats a message across chunks."""
    records = {}
    previous = (0, 0, 0)
    with path.open("rb") as stream:
        for line in stream:
            if kind == "codex":
                if b'"token_count"' not in line or b'"total_token_usage"' not in line:
                    continue
            elif b'"usage"' not in line or b'"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
                if kind == "codex":
                    p = entry.get("payload", {})
                    if entry.get("type") != "event_msg" or p.get("type") != "token_count":
                        continue
                    usage = p["info"]["total_token_usage"]
                    current = tuple(
                        amount(usage.get(k))
                        for k in ("input_tokens", "cached_input_tokens", "output_tokens")
                    )
                    if current == previous:
                        continue
                    # A compacted rollout can restart its cumulative count.
                    if current[0] < previous[0] or current[2] < previous[2]:
                        previous = (0, 0, 0)
                    incoming, cached, outgoing = (max(0, a - b) for a, b in zip(current, previous))
                    previous = current
                    cached = min(cached, incoming)
                    incoming -= cached
                    # Forked transcripts can contain a copy of previous events.
                    identity = (entry["timestamp"], current)
                else:
                    if entry.get("type") != "assistant":
                        continue
                    message = entry["message"]
                    if not str(message.get("model", "")).startswith("claude"):
                        continue
                    usage = message["usage"]
                    incoming = amount(usage.get("input_tokens")) + amount(
                        usage.get("cache_creation_input_tokens")
                    )
                    cached = amount(usage.get("cache_read_input_tokens"))
                    outgoing = amount(usage.get("output_tokens"))
                    identity = (message.get("id") or entry["uuid"], entry.get("requestId"))
                if incoming + cached + outgoing:
                    record = (day(entry["timestamp"]), incoming, cached, outgoing)
                    if identity not in records or sum(record[1:]) >= sum(records[identity][1:]):
                        records[identity] = record
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
                continue
    return records


def readonly(file):
    return sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=2)


def opencode(file, start, totals):
    # Select just counters and a route. No assistant or tool text leaves SQLite.
    with closing(readonly(file)) as db:
        rows = db.execute(
            """
        SELECT time_created, json_extract(data,'$.model.providerID'),
               json_extract(data,'$.tokens.input'),json_extract(data,'$.tokens.cache.read'),
               json_extract(data,'$.tokens.cache.write'),json_extract(data,'$.tokens.output'),
               json_extract(data,'$.tokens.reasoning')
        FROM session_message
        WHERE type='assistant' AND time_created >= ? AND json_valid(data)
        AND json_extract(data,'$.tokens') IS NOT NULL
        """,
            (int(start.timestamp() * 1000),),
        )
        for ts, route, incoming, cached, written, outgoing, reasoning in rows:
            if route not in ROUTES:
                continue
            counts = (
                amount(incoming) + amount(written),
                amount(cached),
                amount(outgoing) + amount(reasoning),
            )
            if sum(counts):
                add(totals[ROUTES[route]][day(ts / 1000)], *counts)


def agy_activity(file, totals):
    with closing(readonly(file)) as db:
        for modified, steps in db.execute("""SELECT last_modified_time,step_count
                FROM conversation_summaries WHERE step_count > 0"""):
            try:
                row = totals["agy"][day(modified)]
                row["calls"] += 1
                row["steps"] += amount(steps)
            except (TypeError, ValueError, OverflowError):
                continue


class Activity:
    def __init__(self, home=None):
        self.home = home or Path.home()
        self.cache = {}

    def collect(self, now):
        start = now.astimezone(NZ).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=29
        )
        dates = [(start + timedelta(days=i)).date().isoformat() for i in range(30)]
        totals = {name: defaultdict(blank) for name in PROVIDERS}
        errors = set()
        updated = {}
        for kind, roots in [
            ("codex", [".codex/sessions", ".codex/archived_sessions"]),
            ("claude", [".claude/projects"]),
        ]:
            if not any((self.home / r).is_dir() for r in roots):
                errors.add(kind)
            events = {}
            for root in roots:
                for path in (self.home / root).rglob("*.jsonl"):
                    try:
                        if path.is_symlink():
                            continue
                        st = path.stat()
                        if st.st_mtime < start.timestamp():
                            continue
                        key = (path, st.st_mtime_ns, st.st_size)
                        if key not in self.cache:
                            self.cache[key] = session_rows(path, kind)
                        updated[key] = self.cache[key]
                        for identity, record in updated[key].items():
                            if identity not in events or sum(record[1:]) > sum(
                                events[identity][1:]
                            ):
                                events[identity] = record
                    except OSError:
                        errors.add(kind)
            for date, incoming, cached, outgoing in events.values():
                add(totals[kind][date], incoming, cached, outgoing)
        self.cache = updated
        try:
            opencode(self.home / ".local/share/opencode/opencode.db", start, totals)
        except (sqlite3.Error, ValueError, TypeError, OSError, OverflowError):
            errors.update(("alibaba", "zai"))
        try:
            agy_activity(self.home / ".gemini/antigravity-cli/conversation_summaries.db", totals)
        except (sqlite3.Error, OSError):
            errors.add("agy")
        return {
            "dates": dates,
            "errors": sorted(errors),
            "daily": {k: [rows[d] for d in dates] for k, rows in totals.items()},
        }


if __name__ == "__main__":
    data = Activity().collect(datetime.now(NZ))
    print("Unavailable:", data["errors"])
    for name, rows in data["daily"].items():
        print(name, {k: sum(row[k] for row in rows) for k in blank()})
