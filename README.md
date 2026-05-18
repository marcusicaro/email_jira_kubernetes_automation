# Alert Autopilot

A Python automation that turns noisy on-call alerts into self-healing incidents. It watches Gmail for Jira / Opsgenie / Datadog alert emails, auto-acknowledges them, and — for known remediation patterns — runs the full fix (Redis `DEL` + Kubernetes pod restart) and posts the result back to the Jira ticket. No human in the loop.

Built originally to drain stuck queues on a multi-site production deployment, but every customer-specific value is read from `.env`, so the same pipeline adapts to any Jira instance, Redis key, or pod label.

---

## How it works

```mermaid
flowchart TD
    Gmail[Gmail Inbox] -->|poll every N seconds| Monitor[GmailMonitor]
    Webhook[Jira Webhook] -->|POST /webhook/jira| Server[FastAPI Server]

    Monitor --> IsJira{Is Jira / Ops<br/>notification?}
    IsJira -->|No| Skip[Skip]
    IsJira -->|Yes| Dedup{Already in<br/>alert_tracker?}
    Dedup -->|Yes| Skip
    Dedup -->|No| QueueAlert{Queue-clear keyword?<br/>clear · limpar · fila · queue}

    QueueAlert -->|Yes| FetchCompany[Fetch ticket's<br/>customer/site via Jira API]
    FetchCompany --> Derive[Derive site slug<br/>from site-mappings.json]
    Derive --> Spawn[Spawn tmux session<br/>+ gnome-terminal]
    Spawn --> Phase1[Phase 1: Redis DEL<br/>via deployment CLI]
    Phase1 --> Phase2[Phase 2: kubectl delete pod<br/>by configured label]
    Phase2 --> Comment[Post internal note +<br/>public 'queue cleared' comment]

    QueueAlert -->|No| Extract[Extract ticket / alert URL]
    Extract --> Browser[Open in browser]
    Browser --> Ack[Acknowledge via Jira REST API<br/>or Selenium for ops alerts]

    Server --> ParseWebhook[Parse webhook payload]
    ParseWebhook --> Browser

    Comment --> Track[Persist outcome to<br/>alert_tracker.json + queue_cleared.json]
    Ack --> Track
```

The whole automation runs in a single Python process. The Redis / Kubernetes side reuses the operator's existing deployment CLI inside a tmux session, so the workflow stays auditable — you can attach to the visible `gnome-terminal` and watch every keystroke.

---

## Features

- **Gmail polling** with OAuth2 (no IMAP / app passwords); incremental — only processes unread mail.
- **Webhook receiver** (FastAPI) for low-latency Jira push notifications.
- **Routed handling** — queue-clear alerts go through the remediation pipeline; everything else gets opened + acknowledged.
- **Two-phase tmux automation**: Redis `DEL` first, then verifies `(integer) 1` vs `(integer) 0` from the response, then kubectl restart. Aborts cleanly if the host prompt or Redis CLI never appears.
- **Configurable for any deployment** — host prefix, Redis command, pod label, Jira custom field IDs, and confirmation comment text all live in `.env`.
- **Persistent deduplication** — `alert_tracker.json` records every processed message ID with its acknowledgement status, queue-clear status, and Redis DEL outcome.
- **Browser fallback for ops alerts** that don't expose a REST API — Selenium clicks the Acknowledge button using the user's logged-in Chrome profile.
- **Auto-skip closed tickets** — if the ticket is `Resolved` / `Closed` / `Done`, no terminal is opened.

---

## Architecture

| File | Role |
|---|---|
| `main.py` | CLI entry point. `--mode gmail`, `--mode webhook`, or both. |
| `gmail_monitor.py` | Polling loop + per-message routing logic. |
| `webhook_server.py` | FastAPI app exposing `POST /webhook/jira`. |
| `utils.py` | Jira client, URL extraction, terminal/tmux automation, helper-script generator, site-slug matcher. |
| `alert_tracker.py` | Append-only JSON store, keyed by Gmail message ID. |
| `config.py` | `pydantic-settings` schema loaded from `.env`. |
| `site-mappings.json` | Deployment-local list of site slugs (gitignored). |

---

## Quick start

```bash
git clone <repo-url>
cd automatio-opener

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env with your Jira credentials + deployment specifics

python main.py --mode gmail
```

First run will open a browser window for the Gmail OAuth consent screen. A `token.json` is cached locally so subsequent runs are headless.

### Prerequisites

- Python 3.8+
- A Google Cloud project with the Gmail API enabled (`credentials.json` placed at the repo root)
- A Jira Cloud API token ([generate one here](https://id.atlassian.com/manage-profile/security/api-tokens))
- For the queue-clear flow: `tmux`, `gnome-terminal`, and a deployment CLI that exposes a host-selector prompt
- For browser-based ops-alert acknowledgement: Chrome + ChromeDriver

---

## Configuration

All settings live in `.env`. See `.env.example` for the full reference. Key sections:

```env
# Jira API
JIRA_BASE_URL=https://yourcompany.atlassian.net
JIRA_USER_EMAIL=you@example.com
JIRA_API_TOKEN=...

# Optional: queue-clear automation
QUEUE_TERMINAL_PATH=/path/to/deploy
REDIS_DEL_COMMAND=DEL queue:requests
K8S_POD_LABEL=app=worker
HOST_PREFIX_PATTERN=host.{site}
SITE_MAPPINGS_FILE=site-mappings.json

# Optional: Jira custom field IDs for site/org lookup
JIRA_FIELD_CUSTOMER_SITE=customfield_XXXXX
JIRA_FIELD_ORG_PARENT=customfield_XXXXX
JIRA_FIELD_ORG_CHILD=customfield_XXXXX
```

Leave `QUEUE_TERMINAL_PATH` unset and the queue-clear flow is disabled — the project degrades gracefully to a pure acknowledger.

---

## Run modes

```bash
python main.py --mode gmail      # Gmail poller only
python main.py --mode webhook    # FastAPI webhook server only (port 8000)
python main.py                   # Both, concurrently
python main.py --debug           # Verbose logging
```

To run as a systemd service:

```ini
[Unit]
Description=Alert Autopilot
After=network.target

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/automatio-opener
ExecStart=/path/to/automatio-opener/venv/bin/python main.py
Restart=always

[Install]
WantedBy=multi-user.target
```

---

## Tech stack

Python · FastAPI · pydantic-settings · Gmail API (OAuth2) · Jira REST API · Selenium · tmux · Kubernetes (`kubectl`) · Redis

---

## Notes for reviewers

This was built to run unattended on a single workstation — there's no scheduler, no queue, no DB. The "persistent state" is two JSON files written atomically. That was a deliberate choice for a single-operator tool; for multi-tenant or horizontal scaling you'd want Redis-backed deduplication and a real job runner.

The tmux + gnome-terminal approach is unusual — it exists because the deployment CLI used here requires an interactive host-selector prompt with autocomplete, which is awkward to script via SSH or `expect`. Driving it via `tmux send-keys` + `tmux capture-pane` turned out to be the most reliable approach, and has the nice side effect of letting the operator watch the automation live.

---

## License

MIT.
