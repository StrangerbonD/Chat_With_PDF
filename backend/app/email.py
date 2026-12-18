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


def _generate_html(subject: str, body: str, code: Optional[str] = None, full_name: Optional[str] = None) -> str:
    safe_name = html.escape(full_name.strip()) if full_name else ""
    name_str = f" <strong>{safe_name}</strong>" if safe_name else ""
    code_block = ""
    if code:
        safe_code = html.escape(code)
        code_block = f"""
        <div style="background-color: #f0fdf4; border: 1px dashed #16a34a; border-radius: 12px; padding: 20px; text-align: center; margin: 20px 0;">
            <span style="font-family: 'Courier New', Courier, monospace; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #166534; display: inline-block;">{safe_code}</span>
        </div>
        <p style="color: #dc2626; font-size: 13px; font-weight: 700; margin-bottom: 6px;">
            Do not share this code with anyone.
        </p>
        <p style="color: #64748b; font-size: 13px; margin-top: 2px; margin-bottom: 24px;">
            (This code will expire in 5 minutes)
        </p>
        """
    body_paragraphs = "".join(
        f"<p style=\"color: #475569; font-size: 14px; line-height: 1.6; margin-bottom: 12px;\">{html.escape(line)}</p>"
        for line in body.split("\n")
        if line.strip()
        and not line.startswith("Your verification code is:")
        and not line.startswith("Your password reset code is:")
        and not line.startswith("Your code is:")
    )

    return f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 560px; margin: 0 auto; padding: 32px 24px; border: 1px solid #e2e8f0; border-radius: 16px; background-color: #ffffff;">
        <h2 style="color: #0e3b2e; font-size: 22px; font-weight: 800; margin-top: 0; margin-bottom: 16px; letter-spacing: -0.5px;">Chat with PDF</h2>
        <p style="color: #1e293b; font-size: 15px; margin-bottom: 12px;">Hello{name_str},</p>
        {body_paragraphs}
        {code_block}
        <hr style="border: none; border-top: 1px solid #f1f5f9; margin: 24px 0;" />
        <p style="color: #334155; font-size: 14px; line-height: 1.6; margin-bottom: 0;">
            Best regards,<br/>
            <strong>Bondhon Das</strong><br/>
            <span style="color: #64748b; font-size: 12px;">Chat with PDF</span>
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
    2. Google Apps Script HTTPS Bridge (Port 443 - sends directly from bondhondas16@gmail.com, works on Render free tier)
    3. Brevo HTTPS API (Port 443 - works on Render free tier for any recipient)
    4. Direct Gmail / Standard SMTP (STARTTLS, Port 587 - works locally for any recipient)
    5. Resend HTTPS API (Fallback)
    """
    s = get_settings()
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
        body,
    )

    # 2. Google Apps Script HTTPS Bridge (Port 443 - direct from user's Gmail, never blocked by Render)
    if s.gas_mail_url:
        try:
            payload = {
                "secret": s.gas_mail_secret.strip(),
                "to": to.strip(),
                "subject": subject,
                "body": body,
                "htmlBody": html_content,
                "senderName": s.brevo_sender_name or "Chat with PDF",
                "replyTo": s.brevo_sender_email or s.smtp_from or "bondhondas16@gmail.com",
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

    # 3. Brevo HTTP API (Port 443 HTTPS - best for Render free tier, sends to any recipient)
    if s.brevo_api_key:
        try:
            sender_email = s.brevo_sender_email or s.smtp_from or "bondhondas16@gmail.com"
            sender_name = s.brevo_sender_name or "Bondhon Das"
            payload = {
                "sender": {"name": sender_name, "email": sender_email.strip()},
                "to": [{"email": to.strip()}],
                "subject": subject,
                "htmlContent": html_content,
                "textContent": body,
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

    # 3. Direct Gmail / Standard SMTP (Direct from bondhondas16@gmail.com to any recipient)
    if s.smtp_user and s.smtp_password:
        from_email = s.smtp_from or "bondhondas16@gmail.com"
        message = MIMEMultipart("alternative")
        message["From"] = f"Bondhon Das <{from_email}>"
        message["Reply-To"] = from_email
        message["To"] = to.strip()
        message["Subject"] = subject
        message.attach(MIMEText(body, "plain", "utf-8"))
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

    # 4. Resend HTTP API (Fallback)
    if s.resend_api_key:
        try:
            from_addr = s.smtp_from if (s.smtp_from and "@resend.dev" in s.smtp_from) else "onboarding@resend.dev"
            payload = {
                "from": f"Bondhon Das (bondhondas16@gmail.com) <{from_addr}>",
                "to": [to.strip()],
                "subject": subject,
                "text": body,
                "html": html_content,
                "reply_to": "bondhondas16@gmail.com",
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
