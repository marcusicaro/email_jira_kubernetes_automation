"""Shared utility functions for the Jira automation."""
import os
import re
import json
import shlex
import subprocess
import unicodedata
import webbrowser
import logging
import time
import shutil
import threading
from typing import Optional, Dict, Callable
from pathlib import Path
from config import settings

logger = logging.getLogger(__name__)

# Keywords that trigger opening a terminal instead of a browser.
# Includes both English and Portuguese variants for multilingual deployments.
QUEUE_KEYWORDS = ['clear', 'limpar', 'fila', 'queue']

# Deployment-specific values are read from settings (see config.py / .env).
QUEUE_TERMINAL_PATH = settings.queue_terminal_path or ''
REDIS_DEL_COMMAND = settings.redis_del_command

# Path to site mappings JSON (list of site/city slugs the deployment serves).
SITE_MAPPINGS_PATH = Path(__file__).parent / settings.site_mappings_file

# Path to queue-cleared log
QUEUE_CLEARED_PATH = Path(__file__).parent / 'queue_cleared.json'

# Directory for helper script logs
HELPER_LOG_DIR = Path('/tmp')


def log_queue_cleared(
    ticket_key: str,
    city_slug: str,
    del_result: Optional[str] = None,
) -> None:
    """
    Record that a queue was cleared for a given ticket.

    Entries are stored in queue_cleared.json keyed by ticket key so you
    can open the file and instantly see which tickets have been handled.

    Args:
        ticket_key: JIRA ticket key
        city_slug:  Site/city identifier that was cleared
        del_result: Optional Redis DEL outcome. One of:
            'key_deleted'   – '(integer) 1' (queue had items, key removed)
            'already_empty' – '(integer) 0' (key did not exist)
            'unconfirmed'   – DEL response could not be parsed
            None            – call site has no result yet (initial launch)
            When provided, the existing entry's del_result is overwritten,
            allowing a follow-up update once the helper confirms.
    """
    from datetime import datetime

    try:
        data = {}
        if QUEUE_CLEARED_PATH.exists():
            with open(QUEUE_CLEARED_PATH, 'r') as f:
                data = json.load(f)

        existing = data.get(ticket_key, {})
        entry = {
            'city_slug': city_slug,
            'cleared_at': existing.get('cleared_at') or datetime.now().isoformat(),
        }
        if del_result is not None:
            entry['del_result'] = del_result
            entry['del_result_at'] = datetime.now().isoformat()
        elif 'del_result' in existing:
            entry['del_result'] = existing['del_result']
            entry['del_result_at'] = existing.get('del_result_at')

        data[ticket_key] = entry

        with open(QUEUE_CLEARED_PATH, 'w') as f:
            json.dump(data, f, indent=2)

        suffix = f" [{del_result}]" if del_result else ""
        logger.info(f"Logged queue clear for {ticket_key} ({city_slug}){suffix}")
    except Exception as e:
        logger.error(f"Failed to log queue clear for {ticket_key}: {e}")


def should_open_terminal(subject: str) -> bool:
    """
    Check if the email subject contains queue-related keywords.

    Args:
        subject: Email subject line

    Returns:
        True if any keyword is found in the subject
    """
    subject_lower = subject.lower()
    return any(keyword in subject_lower for keyword in QUEUE_KEYWORDS)


def open_terminal_in_folder(folder: Optional[str] = None) -> bool:
    """
    Open a new terminal window in the specified folder.

    Args:
        folder: Absolute path to open the terminal in. Defaults to
            QUEUE_TERMINAL_PATH from settings.

    Returns:
        True if successful, False otherwise
    """
    folder = folder or QUEUE_TERMINAL_PATH
    if not folder or not os.path.isdir(folder):
        logger.error(f"Folder does not exist or not configured: {folder!r}")
        return False

    try:
        # Try common Linux terminal emulators in order of preference
        terminals = [
            ['gnome-terminal', '--working-directory', folder],
            ['xfce4-terminal', '--working-directory', folder],
            ['konsole', '--workdir', folder],
            ['xterm', '-e', f'cd {folder} && $SHELL'],
        ]

        for cmd in terminals:
            try:
                subprocess.Popen(cmd, start_new_session=True)
                logger.info(f"Opened terminal in {folder} using {cmd[0]}")
                return True
            except FileNotFoundError:
                continue

        logger.error("No supported terminal emulator found")
        return False
    except Exception as e:
        logger.error(f"Failed to open terminal in {folder}: {e}")
        return False


def clear_redis_queue(
    city_slug: str,
    ticket_key: Optional[str] = None,
    folder: Optional[str] = None,
    on_del_result: Optional[Callable[[str], None]] = None,
) -> bool:
    """
    Automate the full queue-clearing procedure in two phases:

    Phase 1 – Redis DEL
        Open the deployment CLI, select the target host based on
        HOST_PREFIX_PATTERN, and run REDIS_DEL_COMMAND.

    Phase 2 – Restart the target pod
        Open a shell on the same host and run
        ``kubectl delete pod -l <K8S_POD_LABEL>``.

    Both phases run inside a single tmux session so the user can watch
    progress in the attached gnome-terminal.  A background helper script
    drives the interaction via ``tmux send-keys`` / ``tmux capture-pane``.

    All host/Redis/k8s specifics are configurable via .env so this can be
    adapted to any deployment.

    Args:
        city_slug: Site/city identifier inserted into HOST_PREFIX_PATTERN.
        folder: Path to the deploy directory. Defaults to QUEUE_TERMINAL_PATH.

    Returns:
        True if the process was launched successfully, False otherwise
    """
    if not city_slug:
        logger.error("No site slug provided for Redis queue clearing")
        return False

    folder = folder or QUEUE_TERMINAL_PATH
    if not folder:
        logger.error("QUEUE_TERMINAL_PATH not configured")
        return False

    deploy_dir = os.path.join(folder, 'deploy')
    if not os.path.isdir(deploy_dir):
        logger.error(f"Deploy folder does not exist: {deploy_dir}")
        return False

    if not shutil.which('tmux'):
        logger.error("tmux is not installed. Run: sudo apt install tmux")
        return False

    try:
        session_name = f"redis-{city_slug}-{int(time.time()) % 100000}"
        helper_path = f"/tmp/{session_name}-helper.sh"

        # Build and write the helper script that will orchestrate both phases
        helper_script = _build_redis_helper_script(session_name, city_slug, deploy_dir)
        with open(helper_path, 'w') as f:
            f.write(helper_script)
        os.chmod(helper_path, 0o755)

        # Create a detached tmux session with a plain bash shell.
        # The helper script will send 'mhd open:redis' as its first command.
        # This ensures the session survives even if mhd exits unexpectedly.
        subprocess.run(
            ['tmux', 'new-session', '-d', '-s', session_name,
             'bash', '--norc', '-c',
             f'cd {shlex.quote(deploy_dir)} && exec bash'],
            check=True,
        )
        logger.info(f"Created tmux session '{session_name}' running mhd open:redis")

        # Start the helper script in background to automate both phases
        # Log output to a file so we can debug failures
        helper_log = f"/tmp/{session_name}-helper.log"
        helper_log_fh = open(helper_log, 'w')
        subprocess.Popen(
            ['bash', helper_path],
            start_new_session=True,
            stdout=helper_log_fh,
            stderr=helper_log_fh,
        )
        logger.info(f"Helper log: {helper_log}")

        # Open a visible terminal attached to the tmux session.
        # Pass the current environment so DISPLAY is available (required by gnome-terminal).
        env = os.environ.copy()
        if 'DISPLAY' not in env:
            env['DISPLAY'] = ':0'
        term_proc = subprocess.Popen(
            ['gnome-terminal', '--', 'tmux', 'attach-session', '-t', session_name],
            env=env,
            stderr=subprocess.PIPE,
        )
        # gnome-terminal daemonizes immediately (rc=0 is normal); give it a moment to connect
        time.sleep(0.5)

        logger.info(
            f"Launched queue-clear automation for {city_slug}: "
            f"Phase 1: {REDIS_DEL_COMMAND}  |  "
            f"Phase 2: kubectl delete pod -l {settings.k8s_pod_label}"
        )

        if ticket_key or on_del_result:
            threading.Thread(
                target=_post_confirmation_comment,
                args=(helper_log, ticket_key, on_del_result),
                daemon=True,
            ).start()

        return True

    except Exception as e:
        logger.error(f"Failed to launch queue-clear automation for {city_slug}: {e}")
        return False


def _build_redis_helper_script(session_name: str, city_slug: str, deploy_dir: str) -> str:
    """
    Build a bash helper script that automates the full queue-clearing flow
    using ``tmux send-keys`` and ``tmux capture-pane``.

    Phase 1 (Redis DEL):
        1. Wait for the host selection prompt in the deployment CLI
        2. Type the site slug (via HOST_PREFIX_PATTERN) → Enter to select host
        3. Wait for a Redis CLI session
        4. Send the configured REDIS_DEL_COMMAND → Enter

    Phase 2 (Restart the target pod):
        5. After the DEL completes, type ``exit`` to leave redis-cli
        6. Once back at a bash prompt, run ``mhd open:shell``
        7. Wait for the host selection prompt again
        8. Type the site slug → Enter
        9. Wait for the root shell
       10. Run ``kubectl delete pod -l <K8S_POD_LABEL>``

    Args:
        session_name: Name of the tmux session to target
        city_slug: Site/city slug to type into the host prompts
        deploy_dir: Absolute path to the deploy directory

    Returns:
        Bash script content as a string
    """
    host_prefix = settings.host_prefix_pattern.format(site=city_slug)
    pod_label = settings.k8s_pod_label
    return f'''#!/bin/bash
# Auto-generated tmux helper for queue clear + pod restart: {city_slug}
# Session: {session_name}

SESSION="{session_name}"
SITE="{city_slug}"
HOST_PREFIX="{host_prefix}"
DEL_CMD="{REDIS_DEL_COMMAND}"
POD_LABEL="{pod_label}"
DEPLOY_DIR="{deploy_dir}"

log() {{ echo "[queue-helper] $(date +%H:%M:%S) $1"; }}

# Helper: wait for a regex to appear in the tmux pane (up to $2 seconds)
wait_for_pane() {{
    local pattern="$1"
    local timeout="${{2:-60}}"
    for i in $(seq 1 "$timeout"); do
        if ! tmux has-session -t "$SESSION" 2>/dev/null; then
            log "ERROR: tmux session '$SESSION' no longer exists!"
            return 1
        fi
        PANE=$(tmux capture-pane -t "$SESSION" -p 2>/dev/null)
        if echo "$PANE" | grep -qiE "$pattern"; then
            return 0
        fi
        sleep 1
    done
    return 1
}}

# Helper: type text one character at a time so the prompts autocomplete
#         has time to process each keystroke and update suggestions.
type_slowly() {{
    local text="$1"
    local delay="${{2:-0.15}}"
    for (( i=0; i<${{#text}}; i++ )); do
        local char="${{text:$i:1}}"
        tmux send-keys -t "$SESSION" -l "$char"
        sleep "$delay"
    done
}}

# ===================================================================
#  PHASE 1: deployment CLI → Redis DEL
# ===================================================================
log "=== PHASE 1: Redis DEL ==="

# 1-pre. Launch the Redis CLI inside the tmux session
log "Starting mhd open:redis..."
tmux send-keys -t "$SESSION" "mhd open:redis" Enter

# 1a. Wait for the host selection prompt (up to 60 s)
log "Waiting for host selection prompt..."
if ! wait_for_pane "host" 60; then
    log "ERROR: Timed out waiting for host prompt."
    exit 1
fi
log "Host prompt detected."
sleep 2

# 1b. Type the host name character-by-character so the autocomplete
#     can filter properly and highlight the matching suggestion.
#     The prompt autocomplete uses startsWith matching, so we need
#     the full host prefix to match the target entry.
log "Typing host: $HOST_PREFIX"
type_slowly "$HOST_PREFIX"
sleep 2

# 1c. Press Enter to select the highlighted suggestion
log "Selecting host..."
tmux send-keys -t "$SESSION" Enter
sleep 2

# 1d. Wait for a Redis CLI session (up to 120 s)
#     The actual prompt looks like:
#     redis-node-0.redis-headless.default.svc.cluster.local:6379>
#     We match on ":6379>" to avoid false-matching log lines that
#     contain "redis" (e.g. "Found Redis Sentinel pod: redis-node-0").
log "Waiting for Redis connection..."
if ! wait_for_pane ":6379>" 120; then
    log "ERROR: Timed out waiting for Redis prompt (120 s). Redis CLI never connected."
    log "ERROR: Aborting Phase 1 – DEL was NOT sent."
    rm -f "$0"
    exit 1
fi
log "Redis prompt detected."
sleep 2

# 1e. Send the DEL command
log "Running: $DEL_CMD"
tmux send-keys -t "$SESSION" "$DEL_CMD" Enter
sleep 3

# 1f. Verify the DEL response by capturing the tmux pane.
#     Redis replies with "(integer) 1" if the key existed and was
#     deleted, or "(integer) 0" if the key did not exist.
log "Verifying DEL response..."
DEL_OUTPUT=$(tmux capture-pane -t "$SESSION" -p 2>/dev/null)
if echo "$DEL_OUTPUT" | grep -q "(integer) 1"; then
    log "✅ DEL confirmed: (integer) 1 – queue key deleted successfully."
    log "DEL_RESULT=key_deleted"
elif echo "$DEL_OUTPUT" | grep -q "(integer) 0"; then
    log "⚠️ DEL confirmed: (integer) 0 – key did not exist (queue was already empty)."
    log "DEL_RESULT=already_empty"
else
    log "❌ DEL UNCONFIRMED – expected '(integer)' response but not found in pane output."
    log "DEL_RESULT=unconfirmed"
    log "Pane contents (last 10 lines):"
    echo "$DEL_OUTPUT" | tail -10 | while IFS= read -r line; do log "  $line"; done
fi

log "Phase 1 complete."

# ===================================================================
#  PHASE 2: deployment CLI → kubectl delete pod -l <POD_LABEL>
# ===================================================================
log ""
log "=== PHASE 2: Restart target pod ==="

# 2a. Exit the Redis CLI → SSM session → gulp task.
#     Send "exit" to leave redis-cli.  The SSM session and gulp task
#     will unwind on their own, returning us to the bash shell.
log "Exiting Redis CLI..."
tmux send-keys -t "$SESSION" "exit" Enter

# 2b. Wait for the SSM session to close and gulp to finish.
#     Look for the gulp "Finished" line or a bash prompt ($),
#     which signals we're back in the shell.
log "Waiting for gulp/SSM teardown and bash prompt..."
if ! wait_for_pane "Finished|\\$\\s*$|#\\s*$" 60; then
    log "WARNING: Could not detect bash prompt after redis exit."
    # Check if the session is still alive
    if ! tmux has-session -t "$SESSION" 2>/dev/null; then
        log "ERROR: tmux session died during redis exit. Aborting Phase 2."
        rm -f "$0"
        exit 1
    fi
    log "Session still alive, proceeding..."
fi
sleep 2

# 2c. Launch mhd open:shell from the deploy directory
log "Starting mhd open:shell..."
tmux send-keys -t "$SESSION" "cd $DEPLOY_DIR && mhd open:shell" Enter

# 2d. Wait for the host selection prompt (up to 60 s)
log "Waiting for shell host selection prompt..."
if ! wait_for_pane "host|instance" 60; then
    log "ERROR: Timed out waiting for shell host prompt."
    exit 1
fi
log "Shell host prompt detected."
sleep 2

# 2e. Type the host prefix character-by-character for the autocomplete
log "Typing host: $HOST_PREFIX"
type_slowly "$HOST_PREFIX"
sleep 2

log "Selecting host..."
tmux send-keys -t "$SESSION" Enter
sleep 2

# 2f. Wait for the root shell (up to 60 s)
#     SSM sessions typically show "Starting session" or a root prompt
log "Waiting for root shell..."
if ! wait_for_pane "starting session|root@|#" 60; then
    log "WARNING: Could not detect root shell, proceeding anyway..."
fi
sleep 3

# 2g. Delete the target pod using a label selector
KUBECTL_CMD="KUBECONFIG=/etc/rancher/k3s/k3s.yaml kubectl delete pod -l $POD_LABEL"
log "Running: $KUBECTL_CMD"
tmux send-keys -t "$SESSION" "$KUBECTL_CMD" Enter

log "Phase 2 complete – pod restart triggered ($POD_LABEL)."
log ""
log "=== ALL DONE for $SITE ==="

# Clean up this helper script
rm -f "$0"

# Keep the tmux session alive so the attached terminal stays open
tmux send-keys -t "$SESSION" "echo ''; echo '✅ Queue clear complete for $SITE'; echo 'Press Ctrl+C or type exit to close.'" Enter
'''


def get_jira_client():
    """
    Get authenticated JIRA client instance.
    
    Returns:
        JIRA client or None if credentials not configured
    """
    if not settings.jira_user_email or not settings.jira_api_token:
        logger.warning("JIRA credentials not configured")
        return None
    
    try:
        from jira import JIRA
        
        jira_client = JIRA(
            server=settings.jira_base_url,
            basic_auth=(settings.jira_user_email, settings.jira_api_token)
        )
        logger.info("Successfully authenticated with JIRA")
        return jira_client
    except ImportError:
        logger.error("JIRA library not installed. Run: pip install jira")
        return None
    except Exception as e:
        logger.error(f"Failed to authenticate with JIRA: {e}")
        return None


CLOSED_STATUSES = frozenset({
    'closed', 'resolved', 'done', 'canceled', 'cancelled', 'declined',
})


def is_ticket_closed(ticket_key: str) -> bool:
    """
    Check whether a Jira ticket's status is closed (or equivalent).

    Returns True if the ticket status matches any of CLOSED_STATUSES,
    False otherwise (including on errors – safer to attempt the work).
    """
    jira_client = get_jira_client()
    if not jira_client:
        return False

    try:
        issue = jira_client.issue(ticket_key, fields='status')
        status_name = issue.fields.status.name
        is_closed = status_name.lower() in CLOSED_STATUSES
        logger.info(f"Ticket {ticket_key} status: '{status_name}' → closed={is_closed}")
        return is_closed
    except Exception as e:
        logger.error(f"Failed to check status for {ticket_key}: {e}")
        return False


def get_ticket_company(ticket_key: str) -> Optional[Dict[str, str]]:
    """
    Fetch the associated company/site from a Jira ticket.

    Extracts info from the Customer-and-Site, Organisation-Parent, and
    Organisation-Child custom fields (all configurable via .env). Each
    field is optional; only those configured with a JIRA_FIELD_* env var
    are read.

    Args:
        ticket_key: JIRA ticket key

    Returns:
        Dict with site/org info or None if not found. Keys are some
        subset of: customer_site, org_parent, org_child, organization,
        city_slug.
    """
    jira_client = get_jira_client()
    if not jira_client:
        return None

    try:
        issue = jira_client.issue(ticket_key)
        fields = issue.raw.get('fields', {})

        result = {}

        if settings.jira_field_customer_site:
            customer_site = fields.get(settings.jira_field_customer_site)
            if customer_site and isinstance(customer_site, dict):
                result['customer_site'] = customer_site.get('value', '')

        if settings.jira_field_org_parent:
            org_parent = fields.get(settings.jira_field_org_parent)
            if org_parent and isinstance(org_parent, dict):
                result['org_parent'] = org_parent.get('value', '')

        if settings.jira_field_org_child:
            org_child = fields.get(settings.jira_field_org_child)
            if org_child and isinstance(org_child, dict):
                result['org_child'] = org_child.get('value', '')

        orgs = fields.get(settings.jira_field_organizations)
        if orgs and isinstance(orgs, list) and len(orgs) > 0:
            result['organization'] = orgs[0].get('name', '')
        
        if not result:
            logger.warning(f"No company fields found on ticket {ticket_key}")
            return None
        
        # Try to derive city slug from the company name
        city_slug = _derive_city_slug(result.get('customer_site') or result.get('org_child') or result.get('organization', ''))
        if city_slug:
            result['city_slug'] = city_slug
        
        logger.info(f"Company info for {ticket_key}: {result}")
        return result
        
    except Exception as e:
        logger.error(f"Failed to fetch company info for {ticket_key}: {e}")
        return None


def _derive_city_slug(company_name: str) -> Optional[str]:
    """
    Derive a site/city slug from a company name by matching against the
    configured SITE_MAPPINGS_FILE (a JSON list of slugs).

    Args:
        company_name: The company or site name from Jira.

    Returns:
        Matching slug from the mappings file, or None.
    """
    if not company_name:
        return None

    try:
        with open(SITE_MAPPINGS_PATH, 'r') as f:
            cities = json.load(f)
    except Exception as e:
        logger.warning(f"Could not load site mappings file: {e}")
        return None

    # Normalize the company name for comparison (strip accents like á → a)
    name_normalized = unicodedata.normalize('NFD', company_name.lower())
    name_normalized = ''.join(c for c in name_normalized if unicodedata.category(c) != 'Mn')

    # Also prepare a variant with the leading brand word stripped, so a
    # multi-word company name can prefix-match a longer site slug.
    name_words = name_normalized.split()
    name_variants = [name_normalized]
    if len(name_words) > 1:
        name_variants.append(' '.join(name_words[1:]))

    for city_slug in cities:
        # Convert slug to readable form: "site-alpha" -> "site alpha"
        city_readable = city_slug.replace('-', ' ')
        for variant in name_variants:
            # Direction 1: full site name is contained within the company name
            if city_readable in variant:
                logger.info(f"Matched site slug '{city_slug}' from company name")
                return city_slug
            # Direction 2: company location part is a prefix of the site name
            if len(variant) >= 4 and city_readable.startswith(variant):
                logger.info(f"Matched site slug '{city_slug}' from company name (prefix match)")
                return city_slug

    logger.debug(f"No site slug match for company name")
    return None


def add_internal_note(ticket_key: str, note: str) -> bool:
    """
    Add an internal note to a Jira Service Management ticket.

    Internal notes are only visible to agents, not to the customer.

    Args:
        ticket_key: JIRA ticket key
        note: Text of the internal note

    Returns:
        True if successful, False otherwise
    """
    jira_client = get_jira_client()
    if not jira_client:
        return False

    try:
        jira_client.add_comment(ticket_key, note, is_internal=True)
        logger.info(f"Added internal note to {ticket_key}")
        return True
    except Exception as e:
        logger.error(f"Failed to add internal note to {ticket_key}: {e}")
        return False


def add_public_comment(ticket_key: str, comment: str) -> bool:
    """
    Add a public (customer-visible) comment to a Jira ticket.

    Args:
        ticket_key: JIRA ticket key
        comment: Text of the public comment

    Returns:
        True if successful, False otherwise
    """
    jira_client = get_jira_client()
    if not jira_client:
        return False

    try:
        jira_client.add_comment(ticket_key, comment)
        logger.info(f"Added public comment to {ticket_key}: {comment!r}")
        return True
    except Exception as e:
        logger.error(f"Failed to add public comment to {ticket_key}: {e}")
        return False


# How long to wait for the queue-clear helper to confirm DEL before giving up.
# Upper bound: 60s host prompt + 120s Redis prompt + slack for Phase 2 startup.
QUEUE_CLEAR_CONFIRM_TIMEOUT = 300


def _post_confirmation_comment(
    helper_log: str,
    ticket_key: Optional[str] = None,
    on_del_result: Optional[Callable[[str], None]] = None,
) -> None:
    """
    Watch the queue-clear helper log for a DEL outcome.

    Two side effects:
      1. Invokes ``on_del_result(<value>)`` exactly once with one of:
         'key_deleted', 'already_empty', 'unconfirmed', 'phase1_aborted',
         or 'timeout'. The first three come from ``DEL_RESULT=<value>``
         lines emitted by the helper; the last two are synthesized when
         the helper aborts before DEL or the watcher times out.
      2. Posts the configured QUEUE_CLEAR_CONFIRM_COMMENT as a public
         comment on ``ticket_key`` when the DEL succeeded ('key_deleted'
         or 'already_empty').

    Runs in a background thread so the Gmail monitor can keep processing.
    """
    log_path = Path(helper_log)
    deadline = time.time() + QUEUE_CLEAR_CONFIRM_TIMEOUT
    notified = False

    def _notify(result: str) -> None:
        nonlocal notified
        if notified or on_del_result is None:
            notified = True
            return
        try:
            on_del_result(result)
        except Exception as e:
            logger.error(f"on_del_result callback failed for {ticket_key}: {e}")
        notified = True

    while time.time() < deadline:
        if log_path.exists():
            try:
                contents = log_path.read_text()
            except Exception:
                contents = ""

            match = re.search(r'DEL_RESULT=(\w+)', contents)
            if match:
                result = match.group(1)
                _notify(result)
                if ticket_key and result in ('key_deleted', 'already_empty'):
                    confirm_comment = settings.queue_clear_confirm_comment
                    logger.info(
                        f"Queue DEL confirmed for {ticket_key} ({result}) – "
                        f"posting confirmation comment"
                    )
                    add_public_comment(ticket_key, confirm_comment)
                else:
                    logger.info(
                        f"Queue DEL result for {ticket_key}: {result} – "
                        f"skipping public comment"
                    )
                return

            if "Aborting Phase 1" in contents:
                logger.info(
                    f"Queue clear aborted before DEL for {ticket_key} – "
                    f"skipping public comment"
                )
                _notify('phase1_aborted')
                return

        time.sleep(5)

    logger.warning(
        f"Timed out after {QUEUE_CLEAR_CONFIRM_TIMEOUT}s waiting for DEL confirmation "
        f"on {ticket_key} – no public comment posted"
    )
    _notify('timeout')


def acknowledge_jira_ticket(ticket_key: str, comment: Optional[str] = None) -> bool:
    """
    Acknowledge a JIRA ticket by adding a comment.
    
    Args:
        ticket_key: JIRA ticket key (e.g., PROJ-123)
        comment: Optional custom comment text
        
    Returns:
        True if successful, False otherwise
    """
    if not settings.jira_acknowledge_enabled:
        logger.debug("JIRA acknowledgement disabled in settings")
        return False
    
    jira_client = get_jira_client()
    if not jira_client:
        return False
    
    if not comment:
        comment = settings.jira_acknowledge_comment
    
    try:
        # Verify the issue exists first
        issue = jira_client.issue(ticket_key)
        logger.info(f"Found issue {ticket_key}: {issue.fields.summary}")
        
        # Add the acknowledgement comment only if comment is not empty
        if comment and comment.strip():
            jira_client.add_comment(ticket_key, comment)
            logger.info(f"Successfully acknowledged ticket {ticket_key} with comment")
        else:
            logger.info(f"Successfully acknowledged ticket {ticket_key} (no comment)")
        return True
    except Exception as e:
        error_msg = str(e)
        # Check if it's a permission/not found error
        if '404' in error_msg or 'does not exist' in error_msg or 'permission' in error_msg:
            logger.warning(f"Ticket {ticket_key} not found or no permission - skipping acknowledgement")
        else:
            logger.error(f"Failed to acknowledge ticket {ticket_key}: {e}")
        return False


def acknowledge_ops_alert(alert_url: str) -> bool:
    """
    Acknowledge a JIRA Ops alert using browser automation with existing profile.
    
    Args:
        alert_url: The ops alert URL
        
    Returns:
        True if successful, False otherwise
    """
    if not settings.use_browser_automation:
        logger.info(f"Browser automation disabled")
        return False
    
    logger.info(f"Attempting to acknowledge alert via browser automation")
    
    try:
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.chrome.options import Options
        import time
        import os
        
        # Setup Chrome with user profile
        chrome_options = Options()
        
        # Use existing Chrome profile to maintain login session
        if settings.chrome_profile_path:
            chrome_options.add_argument(f'--user-data-dir={settings.chrome_profile_path}')
        else:
            # Default Chrome profile location on Linux
            home = os.path.expanduser('~')
            default_profile = os.path.join(home, '.config', 'google-chrome')
            if os.path.exists(default_profile):
                # Create a copy profile for automation to avoid conflicts
                profile_dir = os.path.join(home, '.config', 'chrome-automation')
                chrome_options.add_argument(f'--user-data-dir={profile_dir}')
                chrome_options.add_argument('--profile-directory=Default')
        
        # Don't run headless so we can see what's happening
        # chrome_options.add_argument('--headless')
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')
        chrome_options.add_argument('--disable-blink-features=AutomationControlled')
        chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
        chrome_options.add_experimental_option('useAutomationExtension', False)
        
        driver = None
        try:
            driver = webdriver.Chrome(options=chrome_options)
        except Exception as e:
            logger.error(f"Could not start Chrome: {e}")
            return False
        
        try:
            logger.info(f"Opening alert page: {alert_url}")
            driver.get(alert_url)
            
            # Wait for page to load and check if we need to login
            time.sleep(3)
            
            # Check if we're on login page
            if 'login' in driver.current_url.lower() or 'id.atlassian.com' in driver.current_url:
                logger.warning("Redirected to login page - authentication required")
                logger.info("Please log in manually in the opened browser window")
                logger.info("Waiting up to 5 minutes for you to log in...")
                
                # Wait up to 5 minutes for login
                for i in range(30):  # 30 iterations of 10 seconds = 5 minutes
                    time.sleep(10)
                    if 'login' not in driver.current_url.lower() and 'id.atlassian.com' not in driver.current_url:
                        logger.info("✅ Login detected! Continuing...")
                        break
                    logger.info(f"Still waiting for login... ({(i+1)*10} seconds elapsed)")
                else:
                    logger.error("Login timeout after 5 minutes - closing browser")
                    driver.quit()
                    return False
            
            # Try to find and click acknowledge button
            # First check if already acknowledged
            try:
                logger.info("Checking current alert status...")
                status_button = WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, '[data-testid="change-status-button"]'))
                )
                current_status = status_button.text.strip()
                logger.info(f"Current status: {current_status}")
                
                if current_status.lower() == "acknowledged":
                    logger.info("✅ Alert is already acknowledged - skipping")
                    driver.quit()
                    return True
                
                # Step 1: Click the status dropdown button
                logger.info("Status not acknowledged, attempting to acknowledge...")
                driver.execute_script("arguments[0].scrollIntoView(true);", status_button)
                time.sleep(0.5)
                status_button.click()
                logger.info("✅ Clicked status dropdown button")
                time.sleep(1)
                
                # Step 2: Click the Acknowledge menu item
                logger.info("Looking for Acknowledge menu item...")
                acknowledge_item = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH, '//button[@role="menuitem"]//p[text()="Acknowledge"]'))
                )
                acknowledge_item.click()
                logger.info("✅ Successfully clicked Acknowledge!")
                button_found = True
                time.sleep(2)
                
            except Exception as e:
                logger.error(f"Failed to acknowledge: {e}")
                logger.warning("Could not find acknowledge button with new selectors")
                button_found = False
            
            if not button_found:
                logger.warning("Could not find acknowledge button")
                logger.info("Keeping browser open for 1 minute in case you need to acknowledge manually...")
                
                # Keep browser open for 1 minute, logging every 10 seconds
                for i in range(6):  # 6 iterations of 10 seconds = 60 seconds
                    time.sleep(10)
                    logger.info(f"Still unable to acknowledge automatically... ({(i+1)*10} seconds elapsed, browser will close in {60-(i+1)*10} seconds)")
                
                logger.info("Closing browser after 1 minute")
            
            driver.quit()
            return button_found
            
        except Exception as e:
            logger.error(f"Error during browser automation: {e}")
            if driver:
                driver.quit()
            return False
            
    except ImportError:
        logger.error("Selenium not installed. Run: pip install selenium")
        return False
    except Exception as e:
        logger.error(f"Error setting up browser automation: {e}")
        return False


def acknowledge_jira_url(url: str, comment: Optional[str] = None) -> bool:
    """
    Acknowledge a JIRA ticket or alert by its URL.
    Extracts the ticket key and acknowledges it.
    
    Args:
        url: JIRA ticket or alert URL
        comment: Optional custom comment text
        
    Returns:
        True if successful, False otherwise
    """
    # If it's an ops alert, try to acknowledge it directly first
    if '/jira/ops/alerts/' in url:
        logger.info(f"Detected ops alert, attempting direct acknowledgement")
        if acknowledge_ops_alert(url):
            return True
        # If direct acknowledgement fails, continue to try finding linked tickets
        logger.info(f"Direct alert acknowledgement failed, looking for linked tickets...")
    
    # First try to extract a ticket key from the URL
    ticket_key = extract_ticket_key(url)
    if ticket_key:
        logger.info(f"Found ticket key in URL: {ticket_key}")
        return acknowledge_jira_ticket(ticket_key, comment)
    
    # If it's an Atlassian URL, try to fetch and find linked issues
    if 'atlassian.net' in url:
        logger.info(f"Processing Atlassian URL: {url}")
        try:
            import requests
            import re
            
            # Use authentication if available
            headers = {}
            auth = None
            if settings.jira_user_email and settings.jira_api_token:
                auth = (settings.jira_user_email, settings.jira_api_token)
            
            response = requests.get(url, allow_redirects=True, auth=auth, headers=headers, timeout=10)
            
            # Check if we were redirected to a ticket
            if '/browse/' in response.url:
                ticket_key = extract_ticket_key(response.url)
                if ticket_key:
                    logger.info(f"URL redirected to ticket: {ticket_key}")
                    return acknowledge_jira_ticket(ticket_key, comment)
            
            # Try to find ticket references in the page content
            # Look for common patterns in the HTML
            content = response.text
            
            # Pattern 1: Look for ticket keys in common formats
            # Match project keys (2+ letters) followed by hyphen and number
            ticket_patterns = [
                r'([A-Z]{2,}-\d+)',  # Standard format like PE-123
                r'"key"\s*:\s*"([A-Z]{2,}-\d+)"',  # JSON format
                r'data-issue-key="([A-Z]{2,}-\d+)"',  # HTML data attribute
                r'/browse/([A-Z]{2,}-\d+)',  # Browse URL
            ]
            
            for pattern in ticket_patterns:
                matches = re.findall(pattern, content)
                if matches:
                    # Filter out common false positives
                    exclude_keys = ['UTF-8', 'ISO-8', 'HTTP-', 'HTTPS-']
                    valid_matches = []
                    for match in matches:
                        if not any(excluded in match for excluded in exclude_keys):
                            valid_matches.append(match)
                    
                    # Try each found ticket until one works
                    for match in valid_matches:
                        logger.info(f"Found ticket key in page content: {match}")
                        if acknowledge_jira_ticket(match, comment):
                            return True
                        # If acknowledgement failed, try next match
                        logger.debug(f"Ticket {match} failed, trying next...")
                
        except Exception as e:
            logger.warning(f"Could not fetch or parse URL: {e}")
    
    logger.warning(f"Could not find or acknowledge ticket for URL: {url}")
    return False


def open_in_browser(url: str) -> bool:
    """
    Open URL in the default or specified browser.
    
    Args:
        url: The URL to open
        
    Returns:
        True if successful, False otherwise
    """
    try:
        browser_type = settings.browser_type.lower()
        
        if browser_type == 'chrome':
            browser = webbrowser.get('google-chrome')
        elif browser_type == 'firefox':
            browser = webbrowser.get('firefox')
        else:
            browser = webbrowser
        
        browser.open(url, new=2)  # new=2 opens in a new tab if possible
        logger.info(f"Successfully opened URL: {url}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to open URL {url}: {str(e)}")
        return False


def extract_jira_ticket_url(text: str, base_url: Optional[str] = None) -> Optional[str]:
    """
    Extract Jira/OpsGenie/alert ticket URL from text (email body, notification, etc.).
    
    Args:
        text: Text to search for Jira URLs
        base_url: Optional Jira base URL to use if only ticket key is found
        
    Returns:
        Jira ticket URL if found, None otherwise
    """
    if not base_url:
        base_url = settings.jira_base_url
    
    # Pattern 1: Atlassian alert URLs (Jira Ops alerts)
    # Example: https://company.atlassian.net/jira/ops/alerts/UUID
    atlassian_alerts_pattern = r'https?://[^\s]+\.atlassian\.net/jira/ops/alerts/[^\s<>\"\')\]]+'
    match = re.search(atlassian_alerts_pattern, text)
    if match:
        url = match.group(0).rstrip('.,;:!?')
        logger.info(f"Found Atlassian alert URL: {url}")
        return url
    
    # Pattern 2: OpsGenie short URLs
    # Example: https://j.opsg.in/a/i/company/UUID
    opsgenie_short_pattern = r'https?://j\.opsg\.in/[^\s<>\"\')\]]+'
    match = re.search(opsgenie_short_pattern, text)
    if match:
        url = match.group(0).rstrip('.,;:!?')
        logger.info(f"Found OpsGenie short URL: {url}")
        return url
    
    # Pattern 3: OpsGenie full alert URLs
    # Example: https://<workspace>.app.opsgenie.com/alert/detail/...
    opsgenie_pattern = r'https?://[^\s]+\.opsgenie\.com/alert/[^\s<>\"\')\]]+(?:/detail/[^\s<>\"\')\]]+)?'
    match = re.search(opsgenie_pattern, text)
    if match:
        url = match.group(0).rstrip('.,;:!?')
        logger.info(f"Found OpsGenie URL: {url}")
        return url
    
    # Pattern 4: Atlassian/Jira browse URLs  
    # Example: https://company.atlassian.net/browse/PROJ-123
    jira_browse_pattern = r'https?://[^\s]+\.atlassian\.net/browse/[A-Z]+-\d+'
    match = re.search(jira_browse_pattern, text)
    if match:
        url = match.group(0).rstrip('.,;:!?')
        logger.info(f"Found Jira browse URL: {url}")
        return url
    
    # Pattern 5: Generic Atlassian URLs (servicedesk, etc.)
    # Example: https://company.atlassian.net/jira/servicedesk/...
    atlassian_pattern = r'https?://[^\s]+\.atlassian\.net/[^\s<>\"\')\]]+(?:issue|ticket|servicedesk)[^\s<>\"\')\]]+'
    match = re.search(atlassian_pattern, text)
    if match:
        url = match.group(0).rstrip('.,;:!?')
        logger.info(f"Found Atlassian URL: {url}")
        return url
    
    # Pattern 6: Just the ticket key (PROJ-123), but must be at least 2 letters before hyphen
    # Avoid matching things like "UTF-8" by requiring at least 2 letters
    key_pattern = r'\b([A-Z]{2,}-\d+)\b'
    match = re.search(key_pattern, text)
    if match:
        ticket_key = match.group(1)
        # Make sure it's not a common abbreviation or encoding
        exclude_keys = ['UTF-8', 'ISO-8']
        if not any(excluded in ticket_key for excluded in exclude_keys):
            url = f"{base_url}/browse/{ticket_key}"
            logger.info(f"Found ticket key {ticket_key}, constructed URL: {url}")
            return url
    
    logger.warning("No ticket URL found in text")
    return None


def extract_ticket_key(text: str) -> Optional[str]:
    """
    Extract Jira ticket key from text.
    
    Args:
        text: Text to search for ticket key
        
    Returns:
        Ticket key (e.g., PROJ-123) if found, None otherwise
    """
    pattern = r'\b([A-Z]+-\d+)\b'
    match = re.search(pattern, text)
    return match.group(1) if match else None


def is_jira_notification(sender: str, subject: str, body: str) -> bool:
    """
    Determine if an email is a Jira notification that contains an actionable ticket/alert.
    
    Args:
        sender: Email sender address
        subject: Email subject
        body: Email body
        
    Returns:
        True if it appears to be a Jira notification with an actionable ticket/alert
    """
    # Exclude informational/non-actionable notifications
    exclude_patterns = [
        'on-call rotation',
        'your on-call',
        'schedule starts',
        'schedule ends',
        'rotation starts',
        'rotation ends',
        'you are now on-call',
        'you are no longer on-call'
    ]
    
    subject_lower = subject.lower()
    body_lower = body.lower()
    
    # Skip informational notifications
    if any(pattern in subject_lower or pattern in body_lower for pattern in exclude_patterns):
        logger.debug(f"Skipping informational notification: {subject[:50]}")
        return False
    
    # Check if sender is from Jira/OpsGenie/Datadog
    notification_domains = ['atlassian.net', 'jira', 'jsm-notifications', 'opsgenie', 'datadoghq.com']
    if any(domain in sender.lower() for domain in notification_domains):
        return True
    
    # Check subject for alert/ticket patterns
    alert_keywords = ['[jira]', 'jira:', 'created:', 'updated:', 'commented:', 'new alert:', 'jira service management', '[datadog]', '[opsgenie]', '[triggered]', '[p1]', '[p2]', '[p3]']
    if any(keyword in subject_lower for keyword in alert_keywords):
        return True
    
    # Check for ticket key pattern in subject or body
    if extract_ticket_key(subject) or extract_ticket_key(body):
        return True
    
    # Check if body contains alert URLs
    if 'opsgenie.com/alert' in body_lower or 'atlassian.net/browse' in body_lower:
        return True
    
    return False
