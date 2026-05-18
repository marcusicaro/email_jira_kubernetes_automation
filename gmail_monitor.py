"""Gmail monitor to watch for Jira notifications and auto-open tickets."""
import os
import time
import base64
import random
import logging
from datetime import datetime
from typing import List, Optional, Dict
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from config import settings, CREDENTIALS_PATH, TOKEN_PATH
from utils import (
    extract_jira_ticket_url, 
    is_jira_notification, 
    open_in_browser,
    extract_ticket_key,
    acknowledge_jira_ticket,
    acknowledge_jira_url,
    add_internal_note,
    is_ticket_closed,
    log_queue_cleared,
    should_open_terminal,
    open_terminal_in_folder,
    clear_redis_queue,
    get_ticket_company
)
from alert_tracker import AlertTracker

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Gmail API scopes
SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']


class GmailMonitor:
    """Monitor Gmail for Jira notifications and auto-open tickets."""
    
    def __init__(self):
        self.service = None
        self.processed_message_ids = set()
        self.last_check_time = None
        self.tracker = AlertTracker()
        
    def authenticate(self) -> bool:
        """
        Authenticate with Gmail API using OAuth2.
        
        Returns:
            True if authentication successful, False otherwise
        """
        creds = None
        
        # Load existing token
        if TOKEN_PATH.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
            except Exception as e:
                logger.warning(f"Failed to load existing token: {e}")
        
        # Refresh or create new credentials
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    logger.info("Refreshed expired credentials")
                except Exception as e:
                    logger.error(f"Failed to refresh credentials: {e}")
                    creds = None
            
            if not creds:
                if not CREDENTIALS_PATH.exists():
                    logger.error(
                        f"Credentials file not found: {CREDENTIALS_PATH}\n"
                        "Please download credentials.json from Google Cloud Console"
                    )
                    return False
                
                try:
                    flow = InstalledAppFlow.from_client_secrets_file(
                        str(CREDENTIALS_PATH), SCOPES
                    )
                    creds = flow.run_local_server(port=0)
                    logger.info("Created new credentials via OAuth flow")
                except Exception as e:
                    logger.error(f"Failed to authenticate: {e}")
                    return False
            
            # Save credentials
            try:
                TOKEN_PATH.write_text(creds.to_json())
                logger.info(f"Saved credentials to {TOKEN_PATH}")
            except Exception as e:
                logger.warning(f"Failed to save credentials: {e}")
        
        try:
            self.service = build('gmail', 'v1', credentials=creds)
            logger.info("Successfully authenticated with Gmail API")
            return True
        except Exception as e:
            logger.error(f"Failed to build Gmail service: {e}")
            return False
    
    def get_unread_messages(self, query: str = "is:unread") -> List[Dict]:
        """
        Get unread messages matching the query.
        
        Args:
            query: Gmail search query
            
        Returns:
            List of message dictionaries
        """
        try:
            results = self.service.users().messages().list(
                userId='me',
                q=query,
                maxResults=10
            ).execute()
            
            messages = results.get('messages', [])
            logger.info(f"Found {len(messages)} unread messages")
            return messages
            
        except HttpError as error:
            logger.error(f"An error occurred: {error}")
            return []
    
    def get_message_details(self, msg_id: str) -> Optional[Dict]:
        """
        Get full details of a message.
        
        Args:
            msg_id: Message ID
            
        Returns:
            Message details dictionary
        """
        try:
            message = self.service.users().messages().get(
                userId='me',
                id=msg_id,
                format='full'
            ).execute()
            return message
        except HttpError as error:
            logger.error(f"Failed to get message {msg_id}: {error}")
            return None
    
    def parse_message(self, message: Dict) -> Dict[str, str]:
        """
        Parse message to extract relevant information.
        
        Args:
            message: Message dictionary from Gmail API
            
        Returns:
            Dictionary with subject, sender, body, and snippet
        """
        headers = message.get('payload', {}).get('headers', [])
        
        # Extract headers
        subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), '')
        sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
        
        # Extract body
        body = ''
        snippet = message.get('snippet', '')
        
        def extract_body_from_payload(payload):
            """Recursively extract body from message payload."""
            nonlocal body
            
            if 'parts' in payload:
                for part in payload['parts']:
                    extract_body_from_payload(part)
            elif 'body' in payload and 'data' in payload['body']:
                try:
                    decoded = base64.urlsafe_b64decode(payload['body']['data']).decode('utf-8')
                    body += decoded
                except Exception as e:
                    logger.debug(f"Failed to decode body part: {e}")
        
        extract_body_from_payload(message.get('payload', {}))
        
        return {
            'subject': subject,
            'sender': sender,
            'body': body or snippet,
            'snippet': snippet
        }
    
    def process_message(self, msg_id: str) -> bool:
        """
        Process a single message and open Jira ticket if found.
        
        Args:
            msg_id: Message ID
            
        Returns:
            True if ticket was opened, False otherwise
        """
        # Check if already processed using tracker
        if self.tracker.is_processed(msg_id):
            if self.tracker.is_acknowledged(msg_id):
                logger.debug(f"Message {msg_id} already processed and acknowledged")
            else:
                logger.debug(f"Message {msg_id} already processed but not acknowledged")
            return False
        
        message = self.get_message_details(msg_id)
        if not message:
            return False
        
        parsed = self.parse_message(message)
        
        # Check if it's a Jira notification
        if not is_jira_notification(parsed['sender'], parsed['subject'], parsed['body']):
            logger.debug(f"Message {msg_id} is not a Jira notification")
            self.processed_message_ids.add(msg_id)
            return False
        
        logger.info(f"Found Jira notification: {parsed['subject']}")
        
        queue_clear_status = None

        # Check if this is a queue/clear notification that needs a terminal
        is_queue_alert = should_open_terminal(parsed['subject'])
        if is_queue_alert:
            logger.info(f"Queue-related keyword detected in: {parsed['subject']}")
            
            # Fetch the associated company to determine which pod to connect to
            ticket_key = extract_ticket_key(parsed['subject'])

            # Skip everything if the ticket is already closed
            if ticket_key and is_ticket_closed(ticket_key):
                logger.info(f"Ticket {ticket_key} is already closed – skipping queue clearing")
                queue_clear_status = 'skipped_ticket_closed'
                text = f"{parsed['subject']} {parsed['body']}"
                ticket_url = extract_jira_ticket_url(text)
                self.tracker.add_alert(
                    msg_id,
                    parsed['subject'],
                    ticket_url,
                    acknowledged=False,
                    queue_clear_status=queue_clear_status,
                )
                self.processed_message_ids.add(msg_id)
                return False
            city_slug = None
            if ticket_key:
                company_info = get_ticket_company(ticket_key)
                if company_info:
                    display_name = (
                        company_info.get('customer_site')
                        or company_info.get('org_child')
                        or company_info.get('organization')
                        or 'unknown'
                    )
                    logger.info(f"Associated company for {ticket_key}: {display_name}")
                    city_slug = company_info.get('city_slug')
                else:
                    logger.warning(f"Could not fetch company info for {ticket_key}")
            
            if city_slug:
                # Auto-connect to the correct Redis pod and clear the queue.
                # The helper runs asynchronously; once it reports DEL_RESULT
                # we persist the integer-0-vs-1 outcome to both stores.
                logger.info(f"Auto-clearing Redis queue for city: {city_slug}")

                def _on_del_result(result: str, _msg_id=msg_id,
                                   _ticket_key=ticket_key, _city_slug=city_slug):
                    self.tracker.set_queue_del_result(_msg_id, result)
                    if _ticket_key and result in ('key_deleted', 'already_empty'):
                        log_queue_cleared(_ticket_key, _city_slug, del_result=result)

                queue_launched = clear_redis_queue(
                    city_slug,
                    ticket_key=ticket_key,
                    on_del_result=_on_del_result,
                )
                queue_clear_status = 'launched' if queue_launched else 'launch_failed'

                # Record that this ticket's queue was cleared
                if ticket_key and queue_launched:
                    log_queue_cleared(ticket_key, city_slug)
                    add_internal_note(ticket_key, settings.queue_clear_internal_note)

                # Successful auto-clear: skip opening the browser (terminal is
                # already open and the internal note + confirmation comment
                # cover the Jira side), but still acknowledge the alert so it
                # doesn't keep paging.
                if queue_launched:
                    text = f"{parsed['subject']} {parsed['body']}"
                    ticket_url = extract_jira_ticket_url(text)
                    self.tracker.add_alert(
                        msg_id,
                        parsed['subject'],
                        ticket_url,
                        acknowledged=False,
                        queue_clear_status=queue_clear_status,
                    )

                    if ticket_url and settings.jira_acknowledge_enabled:
                        if acknowledge_jira_url(ticket_url):
                            self.tracker.mark_acknowledged(msg_id)

                    self.processed_message_ids.add(msg_id)
                    return True
            else:
                # Fallback: open a plain terminal so the user can do it manually
                logger.warning("No city slug found, opening terminal for manual processing")
                terminal_opened = open_terminal_in_folder()
                if terminal_opened:
                    logger.info("Opened terminal for manual queue processing")
                    queue_clear_status = 'manual_terminal_opened'
                else:
                    queue_clear_status = 'manual_terminal_failed'
        
        # Extract Jira ticket URL and run the full acknowledgement flow
        text = f"{parsed['subject']} {parsed['body']}"
        ticket_url = extract_jira_ticket_url(text)
        
        if ticket_url:
            # Track the alert
            self.tracker.add_alert(
                msg_id,
                parsed['subject'],
                ticket_url,
                acknowledged=False,
                queue_clear_status=queue_clear_status,
            )

            logger.info(f"Opening Jira ticket: {ticket_url}")
            success = open_in_browser(ticket_url)
            
            # Try to acknowledge the ticket
            acknowledged = False
            if settings.jira_acknowledge_enabled:
                # Try URL-based acknowledgement first (handles alerts better)
                acknowledged = acknowledge_jira_url(ticket_url)
                if acknowledged:
                    self.tracker.mark_acknowledged(msg_id)
            
            self.processed_message_ids.add(msg_id)
            return success
        else:
            logger.warning(f"Could not extract Jira ticket URL from message {msg_id}")
            # Track even if no URL found, to avoid reprocessing
            self.tracker.add_alert(
                msg_id,
                parsed['subject'],
                None,
                acknowledged=False,
                queue_clear_status=queue_clear_status,
            )
            self.processed_message_ids.add(msg_id)
            return False
    
    def check_for_jira_emails(self):
        """Check for new Jira-related emails and process them."""
        if not self.service:
            logger.error("Not authenticated. Call authenticate() first.")
            return
        
        logger.info("Checking for new Jira emails...")
        
        # Search for unread emails from Jira
        query = f"is:unread from:{settings.jira_email_from}"
        messages = self.get_unread_messages(query)
        
        if not messages:
            logger.info("No new Jira emails found")
            return
        
        for message in messages:
            try:
                self.process_message(message['id'])
            except Exception as e:
                logger.error(f"Error processing message {message['id']}: {e}")
        
        self.last_check_time = datetime.now()
    
    def run(self, interval: Optional[int] = None):
        """
        Run the Gmail monitor continuously.
        
        Args:
            interval: Check interval in seconds (default from settings)
        """
        if interval is None:
            interval = settings.gmail_check_interval
        
        if not self.authenticate():
            logger.error("Failed to authenticate. Exiting.")
            return
        
        logger.info(f"Starting Gmail monitor (checking every {interval} seconds)")
        logger.info(f"Monitoring emails from: {settings.jira_email_from}")
        
        try:
            while True:
                self.check_for_jira_emails()
                logger.info(f"Sleeping for {interval} seconds...")
                time.sleep(interval)
        except KeyboardInterrupt:
            logger.info("Gmail monitor stopped by user")


def run_monitor():
    """Run the Gmail monitor."""
    monitor = GmailMonitor()
    monitor.run()


if __name__ == "__main__":
    run_monitor()
