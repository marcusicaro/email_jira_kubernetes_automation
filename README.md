# Jira Automation - Auto-Open Tickets

Automatically open Jira tickets in your browser when you receive notifications via **Gmail** or **webhooks**.

## 🚀 Features

- **Gmail Monitoring**: Continuously monitors your Gmail inbox for Jira notifications and auto-opens tickets
- **Webhook Listener**: Receives Jira webhooks in real-time and opens tickets immediately
- **Dual Mode**: Run both services simultaneously or individually
- **Smart Parsing**: Automatically extracts Jira ticket URLs from emails and webhook payloads
- **Configurable**: Easy configuration via environment variables
- **Browser Support**: Works with Chrome, Firefox, or system default browser

## 📋 Prerequisites

- Python 3.8 or higher
- Gmail account (for Gmail monitoring)
- Jira instance with webhook capability (for webhook mode)
- Google Cloud project with Gmail API enabled (for Gmail monitoring)

## 🛠️ Installation

### 1. Clone/Navigate to the project

```bash
git clone <repo-url>
cd automatio-opener
```

### 2. Create a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment

```bash
cp .env.example .env
```

Edit `.env` and update the following:

```env
# Your Jira instance URL
JIRA_BASE_URL=https://yourcompany.atlassian.net

# Email address Jira notifications come from
JIRA_EMAIL_FROM=jira@yourcompany.atlassian.net

# Webhook server settings
WEBHOOK_HOST=0.0.0.0
WEBHOOK_PORT=8000

# Gmail check interval (seconds)
GMAIL_CHECK_INTERVAL=60

# Browser preference: chrome, firefox, or default
BROWSER_TYPE=default
```

## 📧 Gmail Setup

### Step 1: Enable Gmail API

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project or select existing one
3. Enable the **Gmail API**:
   - Go to "APIs & Services" → "Library"
   - Search for "Gmail API"
   - Click "Enable"

### Step 2: Create OAuth Credentials

1. Go to "APIs & Services" → "Credentials"
2. Click "Create Credentials" → "OAuth client ID"
3. Configure OAuth consent screen if prompted:
   - User Type: External (or Internal for workspace)
   - Add your email as a test user
   - Scopes: Just need `.../auth/gmail.readonly`
4. Application type: **Desktop app**
5. Download the credentials JSON file
6. Rename it to `credentials.json` and place it in the project root

### Step 3: First-time Authentication

Run the Gmail monitor for the first time:

```bash
python main.py --mode gmail
```

This will:
1. Open a browser window for Google OAuth
2. Ask you to grant Gmail read permissions
3. Create a `token.json` file (stored locally for future use)

## 🪝 Jira Webhook Setup

### Step 1: Expose Local Webhook Endpoint

Since Jira needs to reach your local machine, you need to expose your webhook endpoint. Options:

**Option A: ngrok (Recommended for testing)**

```bash
# Install ngrok from https://ngrok.com
ngrok http 8000
```

Copy the HTTPS URL (e.g., `https://abc123.ngrok.io`)

**Option B: Deploy to a server**

Deploy the webhook server to a cloud server (AWS, DigitalOcean, etc.) with a public IP.

### Step 2: Configure Jira Webhook

1. Go to your Jira instance
2. Navigate to: **Settings** → **System** → **WebHooks**
3. Click **Create a WebHook**
4. Configure:
   - **Name**: Ticket Opener
   - **Status**: Enabled
   - **URL**: `https://your-domain.com/webhook/jira` (or your ngrok URL)
   - **Events**: Select events you want to monitor:
     - Issue Created
     - Issue Updated
     - Issue Assigned to me
     - Comment Created
5. Click **Create**

### Step 3: Test the Webhook

```bash
# Test with curl
curl -X POST http://localhost:8000/webhook/test \
  -H "Content-Type: application/json" \
  -d '{"test": "data"}'
```

## 🎯 Usage

### Run Both Services (Recommended)

```bash
python main.py
```

This runs:
- Webhook server at `http://0.0.0.0:8000`
- Gmail monitor checking every 60 seconds

### Run Webhook Only

```bash
python main.py --mode webhook
```

### Run Gmail Monitor Only

```bash
python main.py --mode gmail
```

### Custom Configuration

```bash
# Custom port
python main.py --webhook-port 9000

# Custom Gmail check interval (30 seconds)
python main.py --gmail-interval 30

# Enable debug logging
python main.py --debug
```

## 📡 API Endpoints

When running the webhook server:

- **GET** `/` - Health check and service info
- **GET** `/health` - Health status
- **POST** `/webhook/jira` - Main Jira webhook endpoint
- **POST** `/webhook/test` - Test endpoint for verification

## 🔍 How It Works

### Gmail Mode

1. Polls Gmail API every 60 seconds (configurable)
2. Searches for unread emails from Jira
3. Parses email content for Jira ticket URLs or keys
4. Opens ticket in browser
5. Marks message as processed (won't open again)

### Webhook Mode

1. Listens for HTTP POST requests from Jira
2. Parses webhook payload for issue information
3. Extracts ticket key (e.g., PROJ-123)
4. Constructs and opens ticket URL in browser

## 🎨 Customization

### Change Browser

In `.env`:

```env
# Use Chrome
BROWSER_TYPE=chrome

# Use Firefox
BROWSER_TYPE=firefox

# Use system default
BROWSER_TYPE=default
```

### Filter Specific Events

Edit `webhook_server.py` to filter specific webhook events:

```python
# Only open tickets for certain events
if webhook_event in ['jira:issue_created', 'jira:issue_assigned']:
    # Open ticket
```

### Custom Email Filters

Edit `gmail_monitor.py` to customize the email search query:

```python
# Only check emails with specific label
query = "is:unread from:jira@company.com label:important"
```

## 🐛 Troubleshooting

### Gmail Issues

**"Failed to authenticate"**
- Ensure `credentials.json` is in the project root
- Check that Gmail API is enabled in Google Cloud Console
- Delete `token.json` and re-authenticate

**"No messages found"**
- Verify `JIRA_EMAIL_FROM` matches your Jira notification sender
- Check Gmail for unread Jira emails manually
- Try broader search in `gmail_monitor.py`

### Webhook Issues

**"Webhook not receiving requests"**
- Ensure webhook server is running
- Check ngrok or server is accessible from internet
- Verify Jira webhook URL is correct
- Check Jira webhook logs for delivery status

**"Failed to open browser"**
- Check `BROWSER_TYPE` setting
- Ensure browser is installed
- Try `BROWSER_TYPE=default`

### General Issues

**"Module not found"**
```bash
pip install -r requirements.txt
```

**Check logs**
```bash
python main.py --debug
```

## 🔐 Security Notes

- `token.json` contains OAuth tokens - keep it private
- `credentials.json` contains OAuth client secrets - keep it private  
- Add both to `.gitignore` (already configured)
- Use HTTPS for webhook endpoint in production
- Consider validating Jira webhook signatures in production

## 📚 Project Structure

```
automatio-opener/
├── main.py              # Main entry point
├── webhook_server.py    # FastAPI webhook server
├── gmail_monitor.py     # Gmail monitoring service
├── utils.py            # Shared utilities
├── config.py           # Configuration management
├── requirements.txt    # Python dependencies
├── .env.example        # Example environment variables
├── .env               # Your environment variables (create this)
├── credentials.json   # Google OAuth credentials (download from GCP)
├── token.json         # Generated after first OAuth (auto-created)
└── README.md          # This file
```

## 🚀 Running as a Service (Optional)

### systemd Service (Linux)

Create `/etc/systemd/system/jira-automation.service`:

```ini
[Unit]
Description=Jira Ticket Auto-Opener
After=network.target

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/automatio-opener
ExecStart=/path/to/automatio-opener/venv/bin/python main.py
Restart=always

[Install]
WantedBy=multi-user.target
```

Enable and start:

```bash
sudo systemctl enable jira-automation
sudo systemctl start jira-automation
sudo systemctl status jira-automation
```

## 📝 License

MIT License - Feel free to modify and use as needed!

## 🤝 Contributing

Suggestions and improvements welcome!

## 📞 Support

For issues or questions:
1. Check the troubleshooting section
2. Review logs with `--debug` flag
3. Check Gmail API and Jira webhook documentation

---

**Happy automating! 🎉**
