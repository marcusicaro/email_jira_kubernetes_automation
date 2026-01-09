"""Main entry point for the Jira automation system."""
import sys
import logging
import argparse
import threading
from typing import Optional

from config import settings
from webhook_server import run_server
from gmail_monitor import GmailMonitor

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def run_webhook_only():
    """Run only the webhook server."""
    logger.info("Starting webhook server only...")
    run_server()


def run_gmail_only():
    """Run only the Gmail monitor."""
    logger.info("Starting Gmail monitor only...")
    monitor = GmailMonitor()
    monitor.run()


def run_both():
    """Run both webhook server and Gmail monitor concurrently."""
    logger.info("Starting both webhook server and Gmail monitor...")
    
    # Start webhook server in a separate thread
    webhook_thread = threading.Thread(target=run_server, daemon=True)
    webhook_thread.start()
    logger.info("Webhook server started in background")
    
    # Run Gmail monitor in the main thread
    logger.info("Starting Gmail monitor in main thread...")
    try:
        run_gmail_only()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        sys.exit(0)


def main():
    """Main entry point with CLI argument parsing."""
    parser = argparse.ArgumentParser(
        description="Jira Automation - Auto-open Jira tickets from Gmail and webhooks"
    )
    
    parser.add_argument(
        '--mode',
        choices=['both', 'webhook', 'gmail'],
        default='both',
        help='Which service(s) to run (default: both)'
    )
    
    parser.add_argument(
        '--webhook-port',
        type=int,
        help=f'Webhook server port (default: {settings.webhook_port})'
    )
    
    parser.add_argument(
        '--gmail-interval',
        type=int,
        help=f'Gmail check interval in seconds (default: {settings.gmail_check_interval})'
    )
    
    parser.add_argument(
        '--debug',
        action='store_true',
        help='Enable debug logging'
    )
    
    args = parser.parse_args()
    
    # Set debug logging if requested
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
        logger.debug("Debug logging enabled")
    
    # Override settings from CLI args
    if args.webhook_port:
        settings.webhook_port = args.webhook_port
    
    if args.gmail_interval:
        settings.gmail_check_interval = args.gmail_interval
    
    # Display configuration
    logger.info("=" * 60)
    logger.info("Jira Automation System")
    logger.info("=" * 60)
    logger.info(f"Mode: {args.mode}")
    logger.info(f"Webhook: http://{settings.webhook_host}:{settings.webhook_port}")
    logger.info(f"Gmail interval: {settings.gmail_check_interval}s")
    logger.info(f"Jira base URL: {settings.jira_base_url}")
    logger.info(f"Browser: {settings.browser_type}")
    logger.info("=" * 60)
    
    # Run the selected mode
    try:
        if args.mode == 'webhook':
            run_webhook_only()
        elif args.mode == 'gmail':
            run_gmail_only()
        else:
            run_both()
    except KeyboardInterrupt:
        logger.info("\nShutdown requested by user")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
