"""Microsoft Graph approval notifications without stored mailbox passwords."""

from html import escape
from pathlib import Path
from urllib.parse import quote

from app.core.exceptions import OperationNotReadyError


class OutlookApprovalNotifier:
    def __init__(
        self,
        client,
        *,
        enabled,
        tenant_id,
        client_id,
        client_secret_file,
        sender,
        recipients,
        approvals_url,
    ):
        self._client = client
        self._enabled = enabled
        self._tenant_id = (tenant_id or "").strip()
        self._client_id = (client_id or "").strip()
        self._secret_file = (client_secret_file or "").strip()
        self._sender = (sender or "").strip()
        self._recipients = tuple(item.strip() for item in recipients if item.strip())
        self._approvals_url = approvals_url.rstrip("/")

    @property
    def configured(self):
        return bool(
            self._enabled
            and self._tenant_id
            and self._client_id
            and self._secret_file
            and self._sender
        )

    def _token(self):
        try:
            secret = Path(self._secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise OperationNotReadyError("Outlook secret file is unavailable") from exc
        response = self._client.post(
            f"https://login.microsoftonline.com/{quote(self._tenant_id)}/oauth2/v2.0/token",
            data={
                "client_id": self._client_id,
                "client_secret": secret,
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            },
        )
        if response.status_code >= 400:
            raise OperationNotReadyError(
                f"Outlook token request failed with HTTP {response.status_code}"
            )
        token = str(response.json().get("access_token") or "").strip()
        if not token:
            raise OperationNotReadyError("Outlook token response contained no token")
        return token

    def send_approval_request(self, deployment, project_name, recipients=None):
        selected_recipients = tuple(
            item.strip() for item in (recipients or self._recipients) if item.strip()
        )
        if not self.configured or not selected_recipients:
            return {"status": "NOT_CONFIGURED", "provider": "microsoft_graph"}
        rows = "".join(
            f"<li><code>{escape(str(item.get('component_id') or ''))}</code>: "
            f"<code>{escape(str(item.get('image_digest') or ''))}</code></li>"
            for item in deployment.component_records
        )
        subject = (
            f"Orvion approval required: {project_name} "
            f"{deployment.environment.value.upper()}"
        )
        body = (
            f"<h2>{escape(subject)}</h2><p>Deployment <code>{deployment.id}</code> "
            f"is waiting for approval.</p><ul>{rows}</ul>"
            f'<p><a href="{escape(self._approvals_url)}">Review in Orvion AI</a></p>'
        )
        response = self._client.post(
            f"https://graph.microsoft.com/v1.0/users/{quote(self._sender)}/sendMail",
            headers={"Authorization": f"Bearer {self._token()}"},
            json={
                "message": {
                    "subject": subject,
                    "body": {"contentType": "HTML", "content": body},
                    "toRecipients": [
                        {"emailAddress": {"address": item}}
                        for item in selected_recipients
                    ],
                },
                "saveToSentItems": True,
            },
        )
        if response.status_code not in {200, 202}:
            raise OperationNotReadyError(
                f"Outlook sendMail failed with HTTP {response.status_code}"
            )
        return {
            "status": "SENT",
            "provider": "microsoft_graph",
            "recipients": len(selected_recipients),
        }
