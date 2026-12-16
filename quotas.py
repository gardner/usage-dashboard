"""Read-only, account-level quota adapters. Do not print commands' raw output."""

import json
import math
import os
import re
import secrets
import select
import ssl
import subprocess
import time
from datetime import datetime, timedelta
from http.client import HTTPSConnection
from pathlib import Path

from activity import NZ


def command(*args, timeout=16, cwd=None):
    return subprocess.check_output(
        args,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        cwd=cwd,
        text=True,
        env={**os.environ, "TZ": "Pacific/Auckland"},
    )


def bucket(label, used, reset=None):
    used = float(used)
    if not math.isfinite(used) or used < 0:
        raise ValueError("invalid usage")
    if isinstance(reset, str) and reset:
        reset = datetime.fromisoformat(reset).timestamp()
    if reset and reset > 10**12:
        reset /= 1000
    return {
        "name": label,
        "left": round(max(0, 100 - used), 1),
        "reset": int(reset) if reset else None,
    }


def parse_codex(result):
    limits = result.get("rateLimits") or result["rateLimitsByLimitId"]["codex"]
    buckets = []
    for slot in ("primary", "secondary"):
        window = limits.get(slot)
        if window:
            duration = window.get("windowDurationMins")
            label = {300: "5-hour", 10080: "Weekly", 1440: "Daily", 43200: "Monthly"}.get(duration)
            buckets.append(
                bucket(
                    label or (f"{duration} min" if duration else slot.title()),
                    window["usedPercent"],
                    window.get("resetsAt"),
                )
            )
    return buckets


def codex():
    # App-server stdio JSON-RPC. End the subprocess immediately after the read.
    with subprocess.Popen(
        ["codex", "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=Path.home(),
    ) as proc:
        try:

            def send(obj):
                proc.stdin.write(json.dumps(obj).encode() + b"\n")
                proc.stdin.flush()

            send(
                {
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "clientInfo": {
                            "name": "local_usage_dashboard",
                            "title": "Meter",
                            "version": "1.0.0",
                        }
                    },
                }
            )
            end = time.monotonic() + 15
            buf = b""
            while time.monotonic() < end:
                if not select.select([proc.stdout], [], [], 0.5)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                lines = (buf + chunk).split(b"\n")
                buf = lines.pop()
                for line in lines:
                    item = json.loads(line)
                    if item.get("id") == 1 and "result" in item:
                        send({"method": "initialized", "params": {}})
                        send({"method": "account/rateLimits/read", "id": 2, "params": None})
                    if item.get("id") == 2:
                        return parse_codex(item["result"])
            raise TimeoutError
        finally:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()


def parse_agy(result):
    groups = result["command"]["data"]["groups"]
    return [
        bucket(
            group["name"].replace(" Models", "").replace(" and GPT models", " + GPT")
            + " · "
            + {"weekly": "Weekly", "5h": "5-hour"}.get(b["window"], b["window"]),
            (1 - float(b["remaining_fraction"])) * 100,
            b.get("reset_time"),
        )
        for group in groups
        for b in group["buckets"]
        if b.get("remaining_fraction") is not None
    ]


def agy():
    return parse_agy(json.loads(command("agy", "usage", "--json", timeout=25)))


class LoginRequired(Exception):
    """A provider requires an interactive sign-in on the Meter host."""


def parse_alibaba(result):
    # bl 2.22 emits flat per{count}{unit}Percentage fields containing fractions.
    # A missing window is not evidence of a full balance or an unlimited plan.
    if not isinstance(result, dict) or result.get("hasQuotaData") is False:
        raise ValueError("No Token Plan quota reported")
    hours = {"Hour": 1, "Day": 24, "Week": 168, "Month": 720}
    singles = {"Hour": "Hourly", "Day": "Daily", "Week": "Weekly", "Month": "Monthly"}
    rows = []
    for field, fraction in result.items():
        match = re.fullmatch(r"per([1-9][0-9]*)(Hour|Day|Week|Month)Percentage", field)
        if not match:
            continue
        if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
            raise ValueError("Invalid Token Plan usage fraction")
        count, unit = int(match[1]), match[2]
        label = singles[unit] if count == 1 else f"{count}-{unit.lower()}"
        reset = result.get(field.removesuffix("Percentage") + "ResetTime")
        rows.append((count * hours[unit], bucket(label, fraction * 100, reset)))
    if not rows:
        raise ValueError("Missing Token Plan usage windows")
    return [row for _, row in sorted(rows, key=lambda pair: pair[0])]


def alibaba():
    # The CLI handles its own Console session. No model key or workspace is needed.
    try:
        raw = command(
            "bl",
            "usage",
            "token-plan",
            "--console-site",
            "international",
            "--console-region",
            "ap-southeast-1",
            "--output",
            "json",
            "--quiet",
            "--timeout",
            "10",
        )
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 3:
            raise LoginRequired from None
        raise
    return parse_alibaba(json.loads(raw))


def parse_zai(result):
    if result.get("code") != 200:
        raise ValueError("Quota unavailable")
    buckets = []
    for row in result["data"]["limits"]:
        if row.get("percentage") is None:
            continue
        n = row.get("number", 1)
        name = {3: f"{n}-hour", 4: "Daily", 5: "Monthly", 6: "Weekly"}.get(row.get("unit"), "Usage")
        if row.get("type") == "TIME_LIMIT":
            name += " · tools"
        item = bucket(name, row["percentage"], row.get("nextResetTime"))
        if row.get("usage") and row.get("remaining") is not None:
            item.update(total=int(row["usage"]), remaining=int(row["remaining"]))
        buckets.append(item)
    return buckets


def zai():
    # Limit the lookup to this one integration. Never persist or forward its response.
    key = os.environ.get("ZAI_API_KEY")
    if not key:
        entries = json.loads(command("opencode", "auth", "export", "zai-coding-plan"))
        selected = [
            entry
            for entry in entries
            if entry.get("integrationID") == "zai-coding-plan" and entry.get("active")
        ]
        if len(selected) != 1:
            raise ValueError("Select a Z.AI account in OpenCode")
        key = selected[0]["value"]["key"]
    # Fixed TLS destination with verified default SSL context (Python 3.11+).
    connection = HTTPSConnection(  # nosemgrep: python.lang.security.audit.httpsconnection-detected.httpsconnection-detected
        "api.z.ai", timeout=10, context=ssl.create_default_context()
    )
    try:
        connection.request(
            "GET",
            "/api/monitor/usage/quota/limit",
            headers={"Authorization": key, "Accept": "application/json"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Quota unavailable")
        return parse_zai(json.loads(response.read(1024 * 1024)))
    finally:
        connection.close()


def reset_time(raw, now):
    # Claude's /usage screen omits the year and sometimes the day.
    clean = re.sub(r"\s+", " ", raw.strip().lower().replace(".", ""))
    clean = re.sub(r"\s+([ap]m)$", r"\1", clean)
    for fmt in ("%b %d, %I:%M%p", "%b %d, %I%p", "%I:%M%p", "%I%p", "%b %d, %H:%M", "%H:%M"):
        try:
            if "%b" in fmt:
                for year in (now.year, now.year + 1):
                    candidate = datetime.strptime(f"{year} {clean}", "%Y " + fmt).replace(tzinfo=NZ)
                    if candidate >= now - timedelta(minutes=1):
                        return candidate.timestamp()
            else:
                parsed = datetime.strptime(clean, fmt)
                candidate = now.replace(
                    hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0
                )
                if candidate < now - timedelta(minutes=1):
                    candidate += timedelta(days=1)
                return candidate.timestamp()
        except ValueError:
            continue
    return None


def parse_claude(text, now):
    # Only read the quota panel, never session content or account identifiers.
    found = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        match = re.match(r"^\s*Current (session|week)(?:\s+\(([^)]*)\))?\s*$", line, re.IGNORECASE)
        if not match:
            continue
        name = "5-hour" if match[1].lower() == "session" else "Weekly"
        if match[2] and match[2].lower() != "all models":
            name += " · " + match[2][:24]
        block = "\n".join(lines[i + 1 : i + 4])
        percent = re.search(r"(\d+(?:\.\d+)?)%\s+used", block)
        reset = re.search(r"Resets\s+([^\n(·]+)", block)
        if percent:
            found.append(
                bucket(name, float(percent[1]), reset_time(reset[1], now) if reset else None)
            )
    return found


def claude():
    # A disposable TUI displays the built-in /usage command. Never send keystrokes,
    # accept a trust prompt, or send a prompt to the model.
    cwd = Path(os.environ.get("METER_CLAUDE_CWD", Path.cwd())).resolve()
    sock = "meter-" + secrets.token_hex(8)

    def tmux(*args):
        return command("tmux", "-L", sock, "-f", "/dev/null", *args, timeout=5, cwd=cwd)

    try:
        tmux(
            "new-session",
            "-d",
            "-s",
            "quota",
            "-x",
            "128",
            "-y",
            "56",
            "env",
            "TZ=Pacific/Auckland",
            "LC_ALL=C.UTF-8",
            "claude",
            "--safe-mode",
            "/usage",
        )
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            time.sleep(0.6)
            screen = tmux("capture-pane", "-p", "-t", "quota")
            if "trust this folder" in screen:
                raise ValueError("Set a trusted working directory")
            result = parse_claude(screen, datetime.now(NZ))
            if result:
                return result
        raise TimeoutError
    finally:
        try:
            tmux("kill-session", "-t", "quota")
        except (OSError, subprocess.SubprocessError):
            pass


READERS = {"codex": codex, "claude": claude, "agy": agy, "alibaba": alibaba, "zai": zai}
