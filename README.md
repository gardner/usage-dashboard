# Meter

A private, single-user dashboard for coding assistant quotas and local activity.
It defaults to IPv4 loopback, serves its own assets and renders times in Pacific/Auckland.

![Meter dashboard](docs/screenshot.webp)

## Run

Open [Meter](http://127.0.0.1:8765/). This workstation runs the enabled
`meter-dashboard.service` user unit. It starts at boot with user lingering
enabled, restarts after a crash and serves the LAN on port 8765. A plain
`./start` uses the installed service settings. Check it with
`systemctl --user status meter-dashboard`. Stop automatic startup with
`systemctl --user disable --now meter-dashboard`.

To install the persistent unit from a checkout at `~/src/usage-dashboard`,
stop any transient copy first. The supplied unit defaults to loopback.

```sh
install -Dm644 meter-dashboard.service ~/.config/systemd/user/meter-dashboard.service
systemctl --user daemon-reload
systemctl --user enable --now meter-dashboard.service
loginctl show-user "$USER" -p Linger
```

Use `systemctl --user edit meter-dashboard` for workstation overrides under
`[Service]`. Set `Environment=METER_HOST=0.0.0.0` only for a trusted network.
Set `Environment=METER_CLAUDE_CWD=%h/src/disco` for a trusted Claude directory
and include the Node.js bin directory in the unit's PATH if using nvm.
Restart with `systemctl --user restart meter-dashboard` after changes.
Without lingering the user service starts on login.

For a temporary service on machines without the installed unit, run
`./start` or `METER_HOST=0.0.0.0 ./start`. Stop it with
`systemctl --user stop meter-dashboard`.

Alternatively, use Python 3.11+ with timezone data in the foreground.

```sh
METER_CLAUDE_CWD="$HOME/src/disco" python3 server.py
```

Set `METER_PORT` to choose another local port. For Claude, choose a directory
you already trust in Claude Code. On this workstation the launcher selects
`~/src/disco` when available. Override it with `METER_CLAUDE_CWD`. Neither
the dashboard nor the launcher accepts a trust prompt.

Compare remaining balances by period. Weekly and monthly quotas sit side by
side. Daily quotas appear when reported, and five-hour quotas have a separate
shaded column. On phones, each period gets its own list. A dash means the
provider did not report that window. A zero means the quota is exhausted.
An exhausted weekly quota greys out the matching five-hour balance.
Named model limits apply only to their own pool. Meter hides Z.AI tool calls
in the dashboard so the percentages reflect remaining model quota.
Select a provider for exact reset times, sources and local counts.

Meter collects usage at startup and every
15 minutes even when all browser tabs are closed. Manual refresh starts a new
15-minute interval and has a 30-second minimum interval. Failed reads
keep the last available numbers with a stale indication.

## JSON for review clients

Use [the ranked model list](http://127.0.0.1:8765/api/rank) for eligible CLI
and model combinations, [the compact quota snapshot](http://127.0.0.1:8765/api/quotas)
to inspect raw windows, or [the full dashboard state](http://127.0.0.1:8765/api/state)
for the activity history. All three are read-only GET requests. Open any address
in a browser without a custom header. From another device use the host's LAN IP.

```sh
curl -fsS http://127.0.0.1:8765/api/rank
curl -fsS 'http://127.0.0.1:8765/api/rank?by=pace'
curl -fsS 'http://127.0.0.1:8765/api/rank?by=tier&min_left=20'
```

`/api/rank` returns a single flat `ranked` list of eligible combinations only,
along with `by`, `minLeft`, `started` and `pending`. Providers that are pending,
missing, failed, stale, expired, exhausted or below `min_left` (default `10`)
are omitted. Each entry has a semantic `id` (e.g. `claude-opus`,
`codex-gpt-6.3-astra`, `agy-neon`, `agy-opus`, `opencode-qwen4-max`), `cli`,
`provider`, `model`, `pool`, `tier` (`flagship` > `high` > `standard`),
effective `left` (minimum across applicable windows), `pace` (percentage points
ahead of or behind linear burn on the longest applicable window), `reset` and
the matching `windows`.

- `by=quota` (default): highest effective `left` first, breaking ties by
  longest-window balance, then `tier`, then soonest reset.
- `by=pace`: highest use-it-or-lose-it surplus (`pace`) first.
- `by=tier`: highest `tier` first while above `min_left`, then highest `left`.
- `min_left=0..100`: minimum percentage left in every applicable window (default
  `10`; exhausted `0%` windows remain excluded).

Edit `models.json` to add, remove or re-tier models. Meter reloads it
automatically when modified.

```sh
curl -fsS http://127.0.0.1:8765/api/quotas
```

In `sources`, keys are `codex`, `claude`, `agy`, `alibaba` and `zai`. Each
successful reading includes `at` (Unix seconds) and a `value` array. Each item
has a window `name`, percentage `left` from 0 to 100 and `reset` in Unix seconds
or null. Manual balances are browser-local and never appear in the JSON.

Skip providers in `pending` or with missing, failed or stale data. The compact
endpoint marks a reading stale after 15 minutes or a failed refresh. Discard
expired windows until refreshed. Check all limits applying to the intended
model. For example, an exhausted weekly allocation blocks a review even if
the five-hour allocation has reset. Antigravity has separate model pools,
and Z.AI's tools allowance is separate from its model limits.

GET returns the cached snapshot without starting any commands. During startup,
poll the snapshot until the relevant providers leave `pending`. For an expired
window or a retry after correcting a connection issue, request a manual refresh.

```sh
curl -fsS -X POST -H 'X-Meter: local' http://127.0.0.1:8765/api/refresh >/dev/null
```

## Where the data comes from

| Provider | Account quota | Activity on this machine |
| --- | --- | --- |
| Codex | [App server](https://developers.openai.com/codex/app-server/) over stdio using `account/rateLimits/read` | Changes in cumulative token counters in local and archived session logs |
| Claude | [Claude Code](https://code.claude.com/docs/en/commands) built-in `/usage` in an isolated tmux session with `--safe-mode` | Local Claude project logs, deduplicated by message and request ID |
| Antigravity | `agy usage --json` | Conversation summaries grouped by most recent activity. Steps cover each conversation's lifetime. Token counts are unavailable. |
| Alibaba | [Bailian CLI](https://www.alibabacloud.com/help/en/model-studio/cli/usage-quota.md) via `bl usage token-plan` (Singapore) | OpenCode v2 message counters for `alibaba-token-plan` and `firmstead-token-plan` |
| Z.AI | [Coding Plan monitor](https://github.com/zai-org/zai-coding-plugins/blob/main/plugins/glm-plan-usage/skills/usage-query-skill/scripts/query-usage.mjs) via an HTTPS GET | OpenCode v2 message counters for `zai-coding-plan` and `zai` |

The installed providers and their existing sign-ins are needed for live reads.
A missing CLI or changed output format affects its own source. Claude requires
tmux and the English usage screen. Its reset times have the precision shown on
that screen. Z.AI uses the active OpenCode credential via a provider-specific
`opencode auth export zai-coding-plan` in memory. Its only destination is the
fixed Z.AI quota URL. No redirects are followed. A foreground process can use
`ZAI_API_KEY` instead. The dashboard does not send model prompts.

### Alibaba Personal Token Plan

Meter uses the international Singapore console on the default Bailian profile.
Install [Bailian CLI](https://docs.modelstudio.console.alibabacloud.com/en/model-studio/cli/installation)
with npm and make sure `bl` and Node.js are on the launcher's PATH. Sign in
as the same OS user that runs Meter. Skip installation and login if already
configured.

```sh
npm install --global --prefix "$HOME/.local" --ignore-scripts bailian-cli@2.22.0
bl auth login --oauth --console-site international --console-region ap-southeast-1
bl usage token-plan --console-site international --console-region ap-southeast-1 --output json
```

The usage command needs a Console session. OpenCode's inference key stays
separate. If the session expires, sign in again on the host and refresh Meter.
Meter displays the remaining percentage for each reported quota window and
its reset time. Check the [Alibaba console](https://modelstudio.console.alibabacloud.com/ap-southeast-1/subscription/token-plan/personal/usage-detail)
for absolute credit counts. [Plan credits and token counts](https://www.alibabacloud.com/help/en/model-studio/token-plan-usage-quota)
are measured differently.

A failed refresh leaves the previous reading marked stale. If live data is
unavailable, the Alibaba panel also accepts a manual entry for this browser.
A successful live reading takes precedence. No sign-in flow is exposed over
the dashboard's HTTP interface.

## Token activity

The calendar uses the existing 30 days of local token counts. Select any
combination of Codex, Claude, Alibaba and Z.AI to sum their activity per day.
Each square shows one New Zealand date. The colour scale runs from zero
to the busiest day in the selection. Hover, focus or tap a day for its
breakdown. Antigravity reports conversations and steps without comparable
token counts, so it stays outside the total.

Switch to the bar chart for 7, 14 or 30 days. Both views share the provider
selection and the cache setting. The quota filter above works independently.

## Interpretation and privacy

Calendar ranges include today. The chart counts input, cache writes and output,
including reported reasoning. Enable cache reads to include previously cached
input. With that switch off, the total can be substantially lower than client
statistics that count every cached input. Local records may omit activity from
another device or client. These counts cannot be used to calculate subscription
credit balances or charges. Bifrost activity is separate from the Alibaba plan.

Python reads local logs and opens the SQLite databases in read-only mode.
Aggregates stay in server memory. The browser receives totals, time buckets
and quota readings. No transcripts, account identifiers or credentials go to
the browser. Theme and manually entered credits use browser local storage.
Meter serves plain HTTP without sign-in. Anyone who can reach its port can
view the usage and quota summaries and request a refresh. Use network mode
only on a trusted network. Do not publish or forward the port to the internet.

## Tests and assets

```sh
python3 -m unittest discover -s tests -v
```

For optional browser checks, run `node --test tests/dashboard.test.cjs`
with Playwright and its Chromium browser installed. These tests serve local
assets and synthetic quota snapshots inside the browser.

Tests use synthetic records without provider requests. Provider icons are from
[Lobe Icons](https://github.com/lobehub/lobe-icons) under the MIT license.
The [Inter](https://github.com/rsms/inter) font is under the SIL Open Font License.
The license texts are included in `static/`.
