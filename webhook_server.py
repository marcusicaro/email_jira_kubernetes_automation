"""Webhook server to receive Jira notifications and auto-open tickets."""
import re
import logging
from typing import Dict, Any, Optional
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel
from config import settings
from utils import open_in_browser, extract_jira_ticket_url

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Jira Ticket Opener - Webhook Server")


class JiraWebhookPayload(BaseModel):
    """Model for Jira webhook payload."""
    webhookEvent: str
    issue: Optional[Dict[str, Any]] = None
    user: Optional[Dict[str, Any]] = None


@app.get("/")
async def root():
    """Health check endpoint."""
    return {
        "status": "running",
        "service": "Jira Ticket Opener - Webhook Server",
        "endpoints": {
            "health": "/",
            "webhook": "/webhook/jira"
        }
    }


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy"}


@app.post("/webhook/jira")
async def jira_webhook(request: Request):
    """
    Receive Jira webhook notifications and auto-open tickets.
    
    Supports events like:
    - jira:issue_created
    - jira:issue_updated
    - jira:issue_assigned
    - comment_created
    """
    try:
        payload = await request.json()
        logger.info(f"Received webhook event: {payload.get('webhookEvent', 'unknown')}")
        
        webhook_event = payload.get('webhookEvent', '')
        issue = payload.get('issue', {})
        
        if not issue:
            logger.warning("No issue data in webhook payload")
            return {"status": "ignored", "reason": "No issue data"}
        
        # Extract issue key (e.g., PROJ-123)
        issue_key = issue.get('key')
        issue_id = issue.get('id')
        
        if not issue_key:
            logger.warning("No issue key found in webhook payload")
            return {"status": "ignored", "reason": "No issue key"}
        
        # Construct Jira ticket URL
        ticket_url = f"{settings.jira_base_url}/browse/{issue_key}"
        
        logger.info(f"Opening Jira ticket: {issue_key} - {ticket_url}")
        
        # Open ticket in browser
        success = open_in_browser(ticket_url)
        
        if success:
            return {
                "status": "success",
                "message": f"Opened ticket {issue_key}",
                "url": ticket_url,
                "event": webhook_event
            }
        else:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to open ticket {issue_key} in browser"
            )
            
    except Exception as e:
        logger.error(f"Error processing webhook: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/webhook/test")
async def test_webhook(request: Request):
    """Test endpoint to verify webhook setup."""
    payload = await request.json()
    logger.info(f"Test webhook received: {payload}")
    return {
        "status": "success",
        "message": "Test webhook received successfully",
        "payload": payload
    }


def run_server():
    """Run the webhook server."""
    import uvicorn
    logger.info(f"Starting webhook server on {settings.webhook_host}:{settings.webhook_port}")
    uvicorn.run(
        app,
        host=settings.webhook_host,
        port=settings.webhook_port,
        log_level="info"
    )


if __name__ == "__main__":
    run_server()
