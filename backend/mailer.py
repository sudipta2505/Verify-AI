"""Send email (password reset links) through any SMTP server, e.g. a Gmail app password or
Brevo's free plan. Settings come from backend/.env:

    SMTP_HOST=smtp.gmail.com   SMTP_PORT=587   SMTP_USER=...   SMTP_PASSWORD=...
    SMTP_FROM="Verify AI <you@example.com>"   PUBLIC_URL=https://verify-ai.tail8d5a31.ts.net

With no SMTP settings, nothing is sent and send() returns False: the caller decides what to do.
"""
import logging
import os
import smtplib
import ssl
import threading
from email.message import EmailMessage

logger = logging.getLogger("verifyai.mail")


def configured():
    return bool(os.getenv("SMTP_HOST") and os.getenv("SMTP_FROM"))


def _send(to, subject, body):
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM")
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    host, port = os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT") or 587)
    user, password = os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD")
    context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as server:
                if user:
                    server.login(user, password or "")
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.starttls(context=context)
                if user:
                    server.login(user, password or "")
                server.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        logger.warning("Email to a user failed: %s", type(error).__name__)


def send(to, subject, body):
    """Send in the background (SMTP can take seconds). False when email is not set up."""
    if not configured():
        return False
    threading.Thread(target=_send, args=(to, subject, body), daemon=True).start()
    return True
