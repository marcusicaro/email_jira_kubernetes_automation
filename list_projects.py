#!/usr/bin/env python3
"""List accessible JIRA projects and recent issues."""
from utils import get_jira_client
from jira import JIRA

print("Fetching your JIRA projects and issues...")
print()

client = get_jira_client()
if not client:
    print("Failed to connect")
    exit(1)

try:
    # Get projects
    print("Your JIRA Projects:")
    print("-" * 50)
    projects = client.projects()
    for project in projects[:10]:
        print(f"  • {project.key}: {project.name}")
    print()
    
    # Get recent issues from first project
    if projects:
        project_key = projects[0].key
        print(f"Recent issues from {project_key}:")
        print("-" * 50)
        
        # Use JQL to search - try newer API version
        try:
            # Simple search without complex JQL
            issues = client.search_issues(f'project={project_key}', maxResults=5)
            for issue in issues:
                print(f"  • {issue.key}: {issue.fields.summary[:60]}")
                print(f"    Status: {issue.fields.status}")
        except Exception as e:
            print(f"Could not fetch issues: {e}")
            # Try alternative method
            print("\nTrying to get issues differently...")
            try:
                # Get issues assigned to you
                issues = client.search_issues('assignee=currentUser()', maxResults=5)
                print("\nIssues assigned to you:")
                for issue in issues:
                    print(f"  • {issue.key}: {issue.fields.summary[:60]}")
            except:
                pass
                
except Exception as e:
    print(f"Error: {e}")

print("\n" + "=" * 50)
print("Pick a ticket key (e.g., PROJ-123) to test acknowledgement")
