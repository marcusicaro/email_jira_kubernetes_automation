"""Alert tracking to avoid reprocessing the same alerts."""
import json
import os
import logging
from datetime import datetime
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

TRACKER_FILE = "alert_tracker.json"


class AlertTracker:
    """Track processed alerts to avoid duplicates."""
    
    def __init__(self, tracker_file: str = TRACKER_FILE):
        self.tracker_file = tracker_file
        self.data = self._load()
    
    def _load(self) -> Dict[str, Any]:
        """Load tracker data from JSON file."""
        if not os.path.exists(self.tracker_file):
            return {}
        
        try:
            with open(self.tracker_file, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to load tracker file: {e}")
            return {}
    
    def _save(self):
        """Save tracker data to JSON file."""
        try:
            with open(self.tracker_file, 'w') as f:
                json.dump(self.data, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save tracker file: {e}")
    
    def is_processed(self, email_id: str) -> bool:
        """
        Check if an email has already been processed.
        
        Args:
            email_id: Email message ID
            
        Returns:
            True if already processed, False otherwise
        """
        return email_id in self.data
    
    def is_acknowledged(self, email_id: str) -> bool:
        """
        Check if an alert has been acknowledged.
        
        Args:
            email_id: Email message ID
            
        Returns:
            True if acknowledged, False otherwise or if not found
        """
        if email_id not in self.data:
            return False
        return self.data[email_id].get('acknowledged', False)
    
    def add_alert(
        self,
        email_id: str,
        subject: str,
        url: Optional[str] = None,
        acknowledged: bool = False,
        queue_clear_status: Optional[str] = None,
    ):
        """
        Add or update an alert in the tracker.
        
        Args:
            email_id: Email message ID
            subject: Email subject
            url: Alert/ticket URL
            acknowledged: Whether the alert has been acknowledged
            queue_clear_status: Queue clear result for queue-related alerts only.
                Examples: launched, launch_failed, manual_terminal_opened,
                manual_terminal_failed, skipped_ticket_closed
        """
        now = datetime.now().isoformat()
        
        if email_id in self.data:
            # Update existing entry
            self.data[email_id]['last_updated'] = now
            if url:
                self.data[email_id]['url'] = url
            if acknowledged:
                self.data[email_id]['acknowledged'] = True
                self.data[email_id]['acknowledged_at'] = now
            if queue_clear_status is not None:
                self.data[email_id]['queue_clear_status'] = queue_clear_status
                self.data[email_id]['queue_clear_updated_at'] = now
        else:
            # Create new entry
            self.data[email_id] = {
                'subject': subject,
                'url': url,
                'acknowledged': acknowledged,
                'first_seen': now,
                'last_updated': now
            }
            if acknowledged:
                self.data[email_id]['acknowledged_at'] = now
            if queue_clear_status is not None:
                self.data[email_id]['queue_clear_status'] = queue_clear_status
                self.data[email_id]['queue_clear_updated_at'] = now
        
        self._save()
        if queue_clear_status is not None:
            logger.info(
                f"Tracked alert: {email_id[:20]}... "
                f"(acknowledged: {acknowledged}, queue_clear_status: {queue_clear_status})"
            )
        else:
            logger.info(f"Tracked alert: {email_id[:20]}... (acknowledged: {acknowledged})")
    
    def set_queue_del_result(self, email_id: str, del_result: str) -> bool:
        """
        Record the Redis DEL outcome reported by the queue-clear helper.

        Args:
            email_id: Email message ID
            del_result: One of 'key_deleted' (integer 1 – queue had items),
                'already_empty' (integer 0 – key did not exist),
                'unconfirmed' (DEL response could not be parsed),
                'phase1_aborted' (helper aborted before DEL),
                'timeout' (watcher timed out without a result).

        Returns:
            True if recorded, False if the email_id is unknown.
        """
        if email_id not in self.data:
            logger.warning(
                f"Cannot record queue_del_result for unknown email: {email_id}"
            )
            return False

        now = datetime.now().isoformat()
        self.data[email_id]['queue_del_result'] = del_result
        self.data[email_id]['queue_del_result_at'] = now
        self.data[email_id]['last_updated'] = now
        self._save()
        logger.info(
            f"Recorded queue_del_result for {email_id[:20]}...: {del_result}"
        )
        return True

    def mark_acknowledged(self, email_id: str) -> bool:
        """
        Mark an alert as acknowledged.
        
        Args:
            email_id: Email message ID
            
        Returns:
            True if successful, False if email not found
        """
        if email_id not in self.data:
            logger.warning(f"Cannot mark unknown email as acknowledged: {email_id}")
            return False
        
        self.data[email_id]['acknowledged'] = True
        self.data[email_id]['acknowledged_at'] = datetime.now().isoformat()
        self.data[email_id]['last_updated'] = datetime.now().isoformat()
        self._save()
        logger.info(f"Marked alert as acknowledged: {email_id[:20]}...")
        return True
    
    def get_alert(self, email_id: str) -> Optional[Dict[str, Any]]:
        """
        Get alert data by email ID.
        
        Args:
            email_id: Email message ID
            
        Returns:
            Alert data dict or None if not found
        """
        return self.data.get(email_id)
    
    def cleanup_old_entries(self, days: int = 30):
        """
        Remove entries older than specified days.
        
        Args:
            days: Number of days to keep entries
        """
        from datetime import timedelta
        
        cutoff = datetime.now() - timedelta(days=days)
        cutoff_iso = cutoff.isoformat()
        
        to_remove = []
        for email_id, data in self.data.items():
            last_updated = data.get('last_updated', data.get('first_seen'))
            if last_updated < cutoff_iso:
                to_remove.append(email_id)
        
        for email_id in to_remove:
            del self.data[email_id]
        
        if to_remove:
            self._save()
            logger.info(f"Cleaned up {len(to_remove)} old entries")
