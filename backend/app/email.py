from __future__ import annotations

import html
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional
import aiosmtplib
import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


def _build_plain_text(body: str, code: Optional[str] = None, full_name: Optional[str] = None) -> str:
    greeting = f"Hello {full_name.strip()}," if full_name and full_name.strip() else "Hello,"
    lines = [greeting, "", body.strip()]
    if code:
        lines.extend([
            "",
            "Your 6-digit verification code is:",
            "",
            f"    {code}",
            "",
            "This code is valid for 5 minutes. If you did not request this email, you can safely ignore it.",
        ])
    lines.extend([
        "",
        "Best regards,",
        "Bondhon Das",
        "Chat with PDF",
    ])
    return "\n".join(lines)


def _generate_html(subject: str, body: str, code: Optional[str] = None, full_name: Optional[str] = None) -> str:
    safe_name = html.escape(full_name.strip()) if full_name and full_name.strip() else ""
    greeting = f"Hello {safe_name}," if safe_name else "Hello,"

    body_paragraphs = "".join(
        f"<p style=\"margin: 0 0 12px 0; color: #222222; font-size: 14px; line-height: 1.6;\">{html.escape(line)}</p>"
        for line in body.split("\n")
        if line.strip()
    )

    code_block = ""
    if code:
        safe_code = html.escape(code)
        code_block = f"""
        <p style="margin: 16px 0 8px 0; color: #222222; font-size: 14px; line-height: 1.6;">
            Your 6-digit verification code is:
        </p>
        <p style="margin: 8px 0 16px 0; padding: 12px 16px; background-color: #f5f5f5; border-radius: 6px; font-family: 'Courier New', Courier, monospace; font-size: 24px; font-weight: 700; letter-spacing: 6px; color: #111111; display: inline-block;">
            {safe_code}
        </p>
        <p style="margin: 0 0 16px 0; color: #555555; font-size: 13px; line-height: 1.6;">
            This code is valid for 5 minutes. If you did not request this email, you can safely ignore it.
        </p>
        """

    return f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 520px; padding: 16px; color: #222222;">
        <p style="margin: 0 0 12px 0; font-size: 14px; line-height: 1.6;">{greeting}</p>
        {body_paragraphs}
        {code_block}
        <p style="margin: 20px 0 0 0; color: #444444; font-size: 14px; line-height: 1.6;">
            Best regards,<br/>
            Bondhon Das<br/>
            Chat with PDF
        </p>
    </div>
    """


async def send_email(
    to: str,
    subject: str,
    body: str,
    code: Optional[str] = None,
    full_name: Optional[str] = None,
) -> bool:
    """
    Send an email via:
    1. Console logging (always logs OTP in server terminal)
    2. Google Apps Script HTTPS Bridge (Port 443 - works on Render free tier)
    3. Brevo HTTPS API (Port 443 Fallback)
    4. Direct Gmail / Standard SMTP (STARTTLS, Port 587 - local fallback)
    5. Resend HTTPS API (Fallback)
    """
    s = get_settings()
    plain_text = _build_plain_text(body, code=code, full_name=full_name)
    html_content = _generate_html(subject, body, code=code, full_name=full_name)

    # 1. Always log to server console
    code_display = f"\nVerification Code (OTP): [ {code} ]\n" if code else ""
    logger.info(
        "\n======================================================================\n"
        "[CHAT WITH PDF EMAIL NOTIFICATION]\n"
        "To: %s\n"
        "Subject: %s\n"
        "----------------------------------------------------------------------"
        "%s"
        "%s\n"
        "======================================================================",
        to,
        subject,
        code_display,
        plain_text,
    )

    # 2. Google Apps Script HTTPS Bridge (Port 443 - never blocked by Render)
    if s.gas_mail_url:
        try:
            payload = {
                "secret": s.gas_mail_secret.strip(),
                "to": to.strip(),
                "subject": subject,
                "body": plain_text,
                "htmlBody": html_content,
                "senderName": s.brevo_sender_name or "Chat with PDF",
                "replyTo": (s.gas_reply_to or "bondhondas016@gmail.com").strip(),
            }
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                res = await client.post(
                    s.gas_mail_url.strip(),
                    headers={"content-type": "application/json"},
                    json=payload,
                )
                if res.status_code == 200:
                    try:
                        data = res.json()
                    except Exception:  # noqa: BLE001
                        data = {}
                    if data.get("ok") is True:
                        logger.info("Email delivered to %s via Google Apps Script", to)
                        return True
                    logger.error("Google Apps Script rejected request: %s", res.text[:300])
                else:
                    logger.error("Google Apps Script HTTP %d: %s", res.status_code, res.text[:300])
        except Exception as exc:  # noqa: BLE001
            logger.error("Google Apps Script attempt failed: %s", exc)

    # 3. Brevo HTTP API (Port 443 HTTPS)
    if s.brevo_api_key:
        try:
            sender_email = s.brevo_sender_email or s.smtp_from or "bondhondas16@gmail.com"
            sender_name = s.brevo_sender_name or "Chat with PDF"
            payload = {
                "sender": {"name": sender_name, "email": sender_email.strip()},
                "to": [{"email": to.strip()}],
                "subject": subject,
                "htmlContent": html_content,
                "textContent": plain_text,
            }
            async with httpx.AsyncClient(timeout=6.0) as client:
                res = await client.post(
                    "https://api.brevo.com/v3/smtp/email",
                    headers={
                        "api-key": s.brevo_api_key.strip(),
                        "content-type": "application/json",
                    },
                    json=payload,
                )
                if res.status_code in (200, 201, 202):
                    logger.info("Email delivered to %s via Brevo API (status %d)", to, res.status_code)
                    return True
                logger.error("Brevo API warning (%d): %s", res.status_code, res.text)
        except Exception as exc:  # noqa: BLE001
            logger.error("Brevo API attempt failed: %s", exc)

    # 4. Direct Gmail / Standard SMTP (Local fallback)
    if s.smtp_user and s.smtp_password:
        from_email = s.smtp_from or "bondhondas16@gmail.com"
        message = MIMEMultipart("alternative")
        message["From"] = f"Chat with PDF <{from_email}>"
        message["Reply-To"] = from_email
        message["To"] = to.strip()
        message["Subject"] = subject
        message.attach(MIMEText(plain_text, "plain", "utf-8"))
        message.attach(MIMEText(html_content, "html", "utf-8"))

        clean_pass = s.smtp_password.replace(" ", "").strip()
        try:
            await aiosmtplib.send(
                message,
                hostname=s.smtp_host,
                port=s.smtp_port,
                username=s.smtp_user.strip(),
                password=clean_pass,
                start_tls=True,
                timeout=6,
            )
            logger.info("Email delivered to %s directly via Gmail SMTP", to)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("SMTP delivery attempt concluded (%s).", exc)

    # 5. Resend HTTP API (Fallback)
    if s.resend_api_key:
        try:
            from_addr = s.smtp_from if (s.smtp_from and "@resend.dev" in s.smtp_from) else "onboarding@resend.dev"
            payload = {
                "from": f"Chat with PDF <{from_addr}>",
                "to": [to.strip()],
                "subject": subject,
                "text": plain_text,
                "html": html_content,
            }
            async with httpx.AsyncClient(timeout=6.0) as client:
                res = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {s.resend_api_key.strip()}",
                        "content-type": "application/json",
                    },
                    json=payload,
                )
                if res.status_code in (200, 201):
                    logger.info("Email delivered to %s via Resend API", to)
                    return True
                logger.error("Resend API warning (%d): %s", res.status_code, res.text)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to send email via Resend API to %s: %s", to, exc)

    return False
