# Meter

A private, single-user dashboard for coding assistant quotas and local activity.
It defaults to IPv4 loopback, serves its own assets and renders times in Pacific/Auckland.

## Run

On this workstation, run `./start` and open [Meter](http://127.0.0.1:8765/).
This starts a transient user service. It does not install a login or boot hook.
Stop it with `systemctl --user stop meter-dashboard`. Run `./start` again after a reboot.

For access from other devices on a trusted network, stop the existing service
and start it on all IPv4 interfaces with `METER_HOST=0.0.0.0 ./start`. Open
`http://<machine-ip>:8765/` on the other device. A plain `./start` after
stopping the service restores loopback-only access.

Alternatively, use Python 3.11+ with timezone data in the foreground.

```sh
METER_CLAUDE_CWD="$HOME/src/disco" python3 server.py
```

Set `METER_PORT` to choose another local port. For Claude, choose a directory
you already trust in Claude Code. On this workstation the launcher selects
`~/src/disco` when available. Override it with `METER_CLAUDE_CWD`. Neither
the dashboard nor the launcher accepts a trust prompt.

Click a card for all windows and local counts. The headline shows the lowest
remaining percentage across the provider's unexpired windows. Antigravity has
separate model pools. The quota table shows them individually. A window without
a known reset has no countdown. The visible tab checks for new readings every
ten minutes. Manual refresh has a 30-second minimum interval. Failed reads
keep the last available numbers with a stale indication.

## JSON for review clients

Use [the compact quota snapshot](http://127.0.0.1:8765/api/quotas) to compare
the available windows, or [the full dashboard state](http://127.0.0.1:8765/api/state)
for the activity history. Both are read-only GET requests. Open either address in
a browser without a custom header. From another device use the host's LAN IP.

```sh
curl -fsS http://127.0.0.1:8765/api/quotas
```

In `sources`, keys are `codex`, `claude`, `agy`, `alibaba` and `zai`. Each
successful reading includes `at` (Unix seconds) and a `value` array. Each item
has a window `name`, percentage `left` from 0 to 100 and `reset` in Unix seconds
or null. Manual balances are browser-local and never appear in the JSON.

Skip providers in `pending` or with missing, failed or stale data. The compact
endpoint marks a reading stale after ten minutes or a failed refresh. Discard
expired windows until refreshed. Check all limits applying to the intended
model. For example, an exhausted weekly allocation blocks a review even if
the five-hour allocation has reset. Antigravity has separate model pools,
and Z.AI's tools allowance is separate from its model limits.

GET returns the cached snapshot without starting any commands. A fresh server
starts empty. If no dashboard tab is open or the data is stale, request one
refresh, then poll the snapshot until the relevant providers leave `pending`.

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

Tests use synthetic records without provider requests. Provider icons are from
[Lobe Icons](https://github.com/lobehub/lobe-icons) under the MIT license.
The [Inter](https://github.com/rsms/inter) font is under the SIL Open Font License.
The license texts are included in `static/`.
