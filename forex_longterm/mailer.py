"""SMTP over implicit TLS. Never include remote replies or credentials in logs."""

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid


def deliver(subject, text):
    try:
        host, user, password, target = (
            os.environ[k]
            for k in ("FX_SMTP_HOST", "FX_SMTP_USER", "FX_SMTP_PASSWORD", "FX_MAIL_TO")
        )
        if not all((host, user, password, target)):
            raise ValueError("configuration")
        message = EmailMessage()
        message["From"] = user
        message["To"] = target
        message["Date"] = formatdate(localtime=False)
        message["Message-ID"] = make_msgid()
        message["Subject"] = subject
        message.set_content(text)
        with smtplib.SMTP_SSL(
            host, 465, timeout=20, context=ssl.create_default_context()
        ) as client:
            client.login(user, password)
            if client.send_message(message):
                raise smtplib.SMTPRecipientsRefused({})
        return True
    except Exception as exc:
        # SMTP replies may contain authentication material. Do not log exc or traceback.
        logging.error("SMTP delivery unconfirmed (%s)", type(exc).__name__)
        return False


if __name__ == "__main__":
    if not deliver("FOREX LONG-TERM test", "Manual SMTP over TLS delivery test."):
        raise SystemExit(1)
    print("SMTP server accepted the test message.")
