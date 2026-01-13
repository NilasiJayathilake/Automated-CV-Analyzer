from flask import Flask, request, redirect, session, url_for
import os
import base64
import json

from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "16062025")

# Allow HTTP for local development (OAuth requires HTTPS in production)
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

# ----------------------------
# 1️⃣ OAuth 2.0 Setup
# ----------------------------
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.labels",
]

# Path to your OAuth client ID JSON (from Google Cloud Console)
CLIENT_SECRETS_FILE = "credentials/google-secret.json"

# ----------------------------
# 2️⃣ Login Route
# ----------------------------
REDIRECT_URI = "https://45e83d1537f9.ngrok-free.app/auth/google/callback"
@app.route("/auth/google")
def auth_google():
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI
    )
    authorization_url, state = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )
    session['state'] = state
    return redirect(authorization_url)

# ----------------------------
# Start the Watch on Gmail
# ----------------------------
def start_watch(creds: Credentials):
    """
    Starts Gmail push notifications for the user's inbox.
    """
    service = build("gmail", "v1", credentials=creds)

    watch_request = {
        "labelIds": ["INBOX"],  # monitor inbox
        "topicName": "projects/careerday-484108/topics/limark_cv_monitor"
    }

    response = service.users().watch(userId="me", body=watch_request).execute()
    print("Gmail watch started. Response:", response)
    return response


# ----------------------------
# 3️⃣ OAuth Callback
# ----------------------------
@app.route("/auth/google/callback")
def auth_callback():
    state = session['state']
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE,
        scopes=SCOPES,
        state=state,
        redirect_uri=REDIRECT_URI
    )
    flow.fetch_token(authorization_response=request.url)

    creds = flow.credentials
    # Save credentials in session (or DB) for later use
    session['credentials'] = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes
    }

    print(session.get('credentials'))
    start_watch(creds)

    return "Google login successful! You can now receive Gmail notifications."



# ----------------------------
# 4️⃣ Gmail Webhook Route
# ----------------------------
@app.route("/api/v1/webhooks/gmail", methods=["POST"])
def gmail_webhook():
    envelope = request.get_json()
    if not envelope or "message" not in envelope:
        return "Bad Request", 400

    message = envelope["message"]
    data = message.get("data")
    if not data:
        print("⚠️ No message data")
        return "ok", 200

    try:
        # Decode the Pub/Sub message payload
        decoded_bytes = base64.urlsafe_b64decode(data + "===")
        payload = json.loads(decoded_bytes.decode("utf-8"))
        print("📩 Gmail notification received:", payload)

        # ----------------------------
        # 5️⃣ Fetch email content using stored credentials
        # ----------------------------
        creds_data = session.get('credentials')
        if not creds_data:
            print("⚠️ No credentials found. Please login first.")
            return "ok", 200

        creds = Credentials(
            token=creds_data['token'],
            refresh_token=creds_data.get('refresh_token'),
            token_uri=creds_data['token_uri'],
            client_id=creds_data['client_id'],
            client_secret=creds_data['client_secret'],
            scopes=creds_data['scopes']
        )

        service = build("gmail", "v1", credentials=creds)

        # Fetch new messages since historyId
        history_id = payload.get('historyId')
        if not history_id:
            print("⚠️ No historyId in notification")
            return "ok", 200

        history_response = service.users().history().list(
            userId='me',
            startHistoryId=history_id,
            historyTypes=['messageAdded']
        ).execute()

        for history_item in history_response.get('history', []):
            for msg_ref in history_item.get('messages', []):
                msg_id = msg_ref['id']
                msg_data = service.users().messages().get(
                    userId='me',
                    id=msg_id,
                    format='full'
                ).execute()

                # Extract email subject
                headers = msg_data.get('payload', {}).get('headers', [])
                subject = next((h['value'] for h in headers if h['name'] == 'Subject'), "(no subject)")

                # Extract plain text body
                body = ""
                parts = msg_data.get('payload', {}).get('parts', [])
                if parts:
                    for part in parts:
                        if part.get('mimeType') == 'text/plain':
                            data_bytes = part['body'].get('data')
                            if data_bytes:
                                body += base64.urlsafe_b64decode(data_bytes + "===").decode("utf-8")
                else:
                    # Some emails have plain text in payload.body.data
                    data_bytes = msg_data.get('payload', {}).get('body', {}).get('data')
                    if data_bytes:
                        body += base64.urlsafe_b64decode(data_bytes + "===").decode("utf-8")

                print("✉️ New Email")
                print("Subject:", subject)
                print("Body:", body)
                print("-" * 50)

    except Exception as e:
        print("⚠️ Failed to decode/fetch message:", e)

    return "ok", 200

# ----------------------------
# 6️⃣ Run Flask
# ----------------------------
if __name__ == "__main__":
    app.run(port=8080)
