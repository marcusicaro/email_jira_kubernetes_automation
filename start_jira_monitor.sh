#!/bin/bash
# Jira Automation - Gmail Monitor Launcher
# Double-click this file to start monitoring Gmail for Jira notifications

cd "$(dirname "$(readlink -f "$0")")"

# Activate virtual environment
source venv/bin/activate

# Start the Gmail monitor
echo "Starting Jira Email Monitor..."
echo "========================================"
echo "Monitoring Gmail for Jira notifications"
echo "Press Ctrl+C to stop"
echo "========================================"

python main.py --mode gmail
