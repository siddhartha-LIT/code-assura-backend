from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.services.approval_notification_service import OutlookApprovalNotifier


class Response:
    def __init__(self, status_code, payload):
        self.status_code, self._payload = status_code, payload

    def json(self):
        return self._payload


class Client:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return (
            Response(200, {"access_token": "token"})
            if url.endswith("/token")
            else Response(202, {})
        )


def test_graph_email_contains_exact_immutable_digest(tmp_path: Path):
    secret = tmp_path / "secret"
    secret.write_text("value", encoding="utf-8")
    client = Client()
    notifier = OutlookApprovalNotifier(
        client,
        enabled=True,
        tenant_id="tenant",
        client_id="client",
        client_secret_file=str(secret),
        sender="siddhartha@lohiyaai.com",
        recipients=("siddhartha@lohiyaai.com",),
        approvals_url="http://localhost:5175/devops/releases",
    )
    deployment = SimpleNamespace(
        id=uuid4(),
        environment=SimpleNamespace(value="qa"),
        component_records=({"component_id": uuid4(), "image_digest": "a" * 64},),
    )

    assert notifier.send_approval_request(deployment, "QAOPS")["status"] == "SENT"
    url, request = client.calls[1]
    assert url.endswith("siddhartha%40lohiyaai.com/sendMail")
    assert "a" * 64 in request["json"]["message"]["body"]["content"]
    assert request["headers"] == {"Authorization": "Bearer token"}


def test_graph_email_remains_disabled_without_configuration():
    notifier = OutlookApprovalNotifier(
        Client(),
        enabled=False,
        tenant_id=None,
        client_id=None,
        client_secret_file=None,
        sender=None,
        recipients=(),
        approvals_url="http://localhost",
    )
    assert (
        notifier.send_approval_request(SimpleNamespace(), "QAOPS")["status"]
        == "NOT_CONFIGURED"
    )


def test_configuration_recipients_override_platform_fallback(tmp_path: Path):
    secret = tmp_path / "secret"
    secret.write_text("value", encoding="utf-8")
    client = Client()
    notifier = OutlookApprovalNotifier(
        client,
        enabled=True,
        tenant_id="tenant",
        client_id="client",
        client_secret_file=str(secret),
        sender="sender@lohiyaai.com",
        recipients=("fallback@lohiyaai.com",),
        approvals_url="http://localhost",
    )
    deployment = SimpleNamespace(
        id=uuid4(),
        environment=SimpleNamespace(value="qa"),
        component_records=(),
    )

    notifier.send_approval_request(
        deployment, "QAOPS", recipients=("approver@lohiyaai.com",)
    )

    recipients = client.calls[1][1]["json"]["message"]["toRecipients"]
    assert recipients == [{"emailAddress": {"address": "approver@lohiyaai.com"}}]
