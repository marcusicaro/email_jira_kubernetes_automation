"""Shared utility functions for the Jira automation."""
import os
import re
import subprocess
import webbrowser
import logging
from typing import Optional
from config import settings

logger = logging.getLogger(__name__)

# Keywords that trigger opening a terminal instead of a browser
QUEUE_KEYWORDS = ['clear', 'limpar', 'fila', 'queue']
QUEUE_TERMINAL_PATH = '/path/to/deploy'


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


def open_terminal_in_folder(folder: str = QUEUE_TERMINAL_PATH) -> bool:
    """
    Open a new terminal window in the specified folder.

    Args:
        folder: Absolute path to open the terminal in

    Returns:
        True if successful, False otherwise
    """
    if not os.path.isdir(folder):
        logger.error(f"Folder does not exist: {folder}")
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
    # Example: https://yourcompany.app.opsgenie.com/alert/detail/...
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
