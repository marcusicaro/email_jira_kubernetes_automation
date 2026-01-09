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
    jira_acknowledge_comment: str = "Ticket acknowledged automatically"
    
    # Browser settings
    browser_type: str = "default"  # chrome, firefox, or default
    chrome_profile_path: Optional[str] = None  # Path to Chrome profile for automation
    use_browser_automation: bool = True  # Use automation to click acknowledge button
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Global settings instance
settings = Settings()

# Project paths
PROJECT_ROOT = Path(__file__).parent
CREDENTIALS_PATH = PROJECT_ROOT / settings.gmail_credentials_file
TOKEN_PATH = PROJECT_ROOT / settings.gmail_token_file
