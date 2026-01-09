#!/usr/bin/env python3
"""Test script to verify JIRA acknowledgement functionality."""
import sys
from config import settings
from utils import get_jira_client, acknowledge_jira_ticket

def test_jira_connection():
    """Test JIRA API connection."""
    print("Testing JIRA API connection...")
    print(f"JIRA URL: {settings.jira_base_url}")
    print(f"JIRA User: {settings.jira_user_email}")
    print(f"API Token configured: {'Yes' if settings.jira_api_token else 'No'}")
    print(f"Acknowledgement enabled: {settings.jira_acknowledge_enabled}")
    print()
    
    client = get_jira_client()
    if not client:
        print("❌ Failed to connect to JIRA")
        return False
    
    print("✅ Successfully connected to JIRA!")
    
    # Get current user info
    try:
        myself = client.myself()
        print(f"✅ Authenticated as: {myself['displayName']} ({myself['emailAddress']})")
        return True
    except Exception as e:
        print(f"❌ Failed to get user info: {e}")
        return False


def test_acknowledge_ticket(ticket_key):
    """Test acknowledging a specific ticket."""
    print(f"\nTesting acknowledgement for ticket: {ticket_key}")
    
    # First, verify the ticket exists
    client = get_jira_client()
    if not client:
        return False
    
    try:
        issue = client.issue(ticket_key)
        print(f"✅ Found ticket: {issue.fields.summary}")
        print(f"   Status: {issue.fields.status}")
        print(f"   Type: {issue.fields.issuetype}")
    except Exception as e:
        print(f"❌ Could not find ticket {ticket_key}: {e}")
        return False
    
    # Now try to acknowledge it
    success = acknowledge_jira_ticket(ticket_key)
    
    if success:
        print(f"✅ Successfully acknowledged ticket {ticket_key}")
        print(f"   Comment: '{settings.jira_acknowledge_comment}'")
    else:
        print(f"❌ Failed to acknowledge ticket {ticket_key}")
    
    return success


if __name__ == "__main__":
    print("=" * 60)
    print("JIRA Acknowledgement Test")
    print("=" * 60)
    print()
    
    # Test connection
    if not test_jira_connection():
        print("\n⚠️  Connection failed. Please check your credentials in .env file")
        sys.exit(1)
    
    # Test acknowledgement if ticket key provided
    if len(sys.argv) > 1:
        ticket_key = sys.argv[1].upper()
        test_acknowledge_ticket(ticket_key)
    else:
        print("\n" + "=" * 60)
        print("To test acknowledgement, run:")
        print("  python test_jira_acknowledgement.py TICKET-123")
        print("=" * 60)
