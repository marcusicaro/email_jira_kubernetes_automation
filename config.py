"""Configuration management for Jira automation."""
import os
from pathlib import Path
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Webhook settings
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8000
    
    # Gmail settings
    gmail_check_interval: int = 60
    gmail_credentials_file: str = "credentials.json"
    gmail_token_file: str = "token.json"
    
    # Jira settings
    jira_email_from: str = "jira@yourcompany.atlassian.net"
    jira_base_url: str = "https://yourcompany.atlassian.net"
    jira_user_email: Optional[str] = None  # Your Jira email
    jira_api_token: Optional[str] = None   # Your Jira API token
    jira_acknowledge_enabled: bool = False  # Enable auto-acknowledge
    jira_acknowledge_comment: str = ""
    
    # Browser settings
    browser_type: str = "default"  # chrome, firefox, or default
    chrome_profile_path: Optional[str] = None  # Path to Chrome profile for automation
    use_browser_automation: bool = True  # Use automation to click acknowledge button

    # Queue-clearing automation (deployment-specific; all optional)
    queue_terminal_path: Optional[str] = None      # Path to the deploy directory
    redis_del_command: str = "DEL queue:requests"  # Redis command to clear the queue
    k8s_pod_label: str = "app=worker"              # kubectl label selector for the pod to restart
    host_prefix_pattern: str = "host.{site}"       # Template for host prompt (site = city/site slug)
    site_mappings_file: str = "site-mappings.json" # JSON list of site/city slugs the deployment serves
    queue_clear_confirm_comment: str = "queue cleared"   # Public Jira comment posted on success
    queue_clear_internal_note: str = "cleared the queue" # Internal Jira note posted on launch

    # Jira custom field IDs (instance-specific)
    jira_field_customer_site: Optional[str] = None    # "Customer and Site" field
    jira_field_org_parent: Optional[str] = None       # "Organisation Parent" field
    jira_field_org_child: Optional[str] = None        # "Organisation Child" field
    jira_field_organizations: str = "customfield_10002"  # "Organizations" list (Jira default)

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Global settings instance
settings = Settings()

# Project paths
PROJECT_ROOT = Path(__file__).parent
CREDENTIALS_PATH = PROJECT_ROOT / settings.gmail_credentials_file
TOKEN_PATH = PROJECT_ROOT / settings.gmail_token_file
