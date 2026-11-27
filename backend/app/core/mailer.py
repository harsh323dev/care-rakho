"""Transactional email delivery supporting Resend HTTPS API and standard SMTP."""

import asyncio
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from app.core.config import Settings


@dataclass(frozen=True)
class EmailDeliveryResult:
    """Result of attempting to dispatch a transactional email."""

    sent: bool
    provider: str  # resend | smtp | not_configured | error
    detail: str = ""


def _send_via_smtp_sync(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    use_tls: bool,
    mail_from: str,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = mail_from
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if use_tls:
                server.starttls()
            server.login(user, password)
            server.send_message(msg)


async def send_password_reset_email(
    to_email: str,
    reset_code: str,
    settings: Settings,
) -> EmailDeliveryResult:
    """Send 6-digit password reset email via Resend API or configured SMTP server."""
    subject = "CareRakho Password Reset Code"
    text_body = (
        f"Namaste,\n\n"
        f"Your CareRakho password reset code is: {reset_code}\n\n"
        f"This code expires in 15 minutes. Do not share it with anyone.\n"
        f"If you did not request a password reset, you can safely ignore this email.\n\n"
        f"- CareRakho Health Companion"
    )
    html_body = (
        "<div style='font-family:sans-serif;max-width:480px;margin:0 auto;padding:24px;"
        "border:1px solid #e2e8f0;border-radius:16px;background:#ffffff;'>"
        "<h2 style='color:#0f766e;margin-top:0;'>CareRakho Password Reset</h2>"
        "<p style='color:#334155;font-size:15px;'>Namaste! Enter this 6-digit code to set a new password:</p>"
        f"<div style='font-size:32px;font-weight:800;letter-spacing:6px;text-align:center;"
        f"padding:16px;border-radius:12px;background:#f0fdfa;color:#0f766e;margin:20px 0;'>{reset_code}</div>"
        "<p style='color:#64748b;font-size:13px;'>This code is valid for 15 minutes.</p>"
        "</div>"
    )

    resend_key = settings.resend_api_key.strip()
    sender_addr = settings.mail_from.strip() or "CareRakho <onboarding@resend.dev>"

    if resend_key:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {resend_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": sender_addr,
                        "to": [to_email],
                        "subject": subject,
                        "text": text_body,
                        "html": html_body,
                    },
                )
            if resp.is_success:
                return EmailDeliveryResult(sent=True, provider="resend")
            return EmailDeliveryResult(
                sent=False,
                provider="error",
                detail=f"Resend API rejected request ({resp.status_code}): {resp.text[:200]}",
            )
        except Exception as exc:
            return EmailDeliveryResult(sent=False, provider="error", detail=str(exc))

    smtp_host = settings.smtp_host.strip()
    smtp_user = settings.smtp_user.strip()
    smtp_pass = settings.smtp_password.strip()
    if smtp_host and smtp_user and smtp_pass:
        from_header = settings.mail_from.strip()
        if "onboarding@resend.dev" in from_header and "@" in smtp_user:
            from_header = f"CareRakho <{smtp_user}>"
        try:
            await asyncio.to_thread(
                _send_via_smtp_sync,
                host=smtp_host,
                port=settings.smtp_port,
                user=smtp_user,
                password=smtp_pass,
                use_tls=settings.smtp_use_tls,
                mail_from=from_header,
                to_email=to_email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
            )
            return EmailDeliveryResult(sent=True, provider="smtp")
        except Exception as exc:
            return EmailDeliveryResult(sent=False, provider="error", detail=str(exc))

    return EmailDeliveryResult(
        sent=False,
        provider="not_configured",
        detail="No RESEND_API_KEY or SMTP credentials configured on server.",
    )
