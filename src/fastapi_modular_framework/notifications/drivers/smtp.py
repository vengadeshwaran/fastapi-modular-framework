"""SMTP mail driver built on the standard library (``email`` + ``smtplib``).

No SMTP protocol code of our own: messages are built with :class:`email.message.EmailMessage`
and sent with :mod:`smtplib` (STARTTLS or implicit TLS, optional login), in a worker thread
so the event loop never blocks. ``MAIL_TIMEOUT`` bounds the connection and every socket
operation. A new connection is used per message (simple and robust; use an API provider
driver for high volume).

Safety: the password is a ``SecretStr`` that is only read at login time; errors are mapped
to fixed messages, so server responses (which may echo addresses) and credentials never reach
logs, results or the database. Content is never logged.
"""

import asyncio
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formataddr
import smtplib
import socket
import ssl
from typing import Any

from fastapi_modular_framework.notifications.contracts import MailDriver
from fastapi_modular_framework.notifications.exceptions import AttachmentError, ChannelDeliveryError, DeliveryTimeoutError
from fastapi_modular_framework.notifications.messages import MailMessage

SmtpFactory = Callable[..., Any]


class SmtpMailDriver(MailDriver):
    name = "smtp"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        from_address: str,
        from_name: str = "",
        username: str = "",
        password: str = "",
        use_tls: bool = True,
        use_ssl: bool = False,
        timeout: int = 10,
        max_attachment_size: int = 5_242_880,
        smtp_class: SmtpFactory | None = None,
        smtp_ssl_class: SmtpFactory | None = None,
    ) -> None:
        self.host, self.port = host, port
        self.from_address, self.from_name = from_address, from_name
        self.use_tls, self.use_ssl, self.timeout = use_tls, use_ssl, timeout
        self.username = username
        self._password = password  # never exposed by repr/str
        self._max_attachment = max_attachment_size
        self._smtp = smtp_class or smtplib.SMTP
        self._smtp_ssl = smtp_ssl_class or smtplib.SMTP_SSL

    def __repr__(self) -> str:
        return f"SmtpMailDriver(host={self.host!r}, port={self.port}, tls={self.use_tls}, ssl={self.use_ssl})"

    # -- building ---------------------------------------------------------------------
    def build(self, to: str, message: MailMessage) -> EmailMessage:
        total = sum(len(a.content) for a in message.attachments)
        if total > self._max_attachment:
            raise AttachmentError(f"The attachments total {total} bytes; the limit is {self._max_attachment}.")
        email = EmailMessage()
        email["From"] = formataddr((self.from_name, self.from_address)) if self.from_name else self.from_address
        email["To"] = to
        if message.cc:
            email["Cc"] = ", ".join(message.cc)
        if message.reply_to:
            email["Reply-To"] = message.reply_to
        email["Subject"] = message.subject
        if message.body:
            email.set_content(message.body)
            if message.html:
                email.add_alternative(message.html, subtype="html")
        else:
            email.set_content(message.html or "", subtype="html")
        for attachment in message.attachments:
            main, _, sub = attachment.content_type.partition("/")
            email.add_attachment(bytes(attachment.content), maintype=main, subtype=sub, filename=attachment.filename)
        return email

    # -- sending ------------------------------------------------------------------------
    async def send(self, to: str, message: MailMessage) -> None:
        email = self.build(to, message)
        recipients = [to, *message.cc, *message.bcc]  # bcc is never put in a header
        await asyncio.to_thread(self._deliver, email, recipients)

    def _deliver(self, email: EmailMessage, recipients: list[str]) -> None:
        try:
            if self.use_ssl:
                client = self._smtp_ssl(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
            else:
                client = self._smtp(self.host, self.port, timeout=self.timeout)
            with client:
                if self.use_tls and not self.use_ssl:
                    client.starttls(context=ssl.create_default_context())
                if self.username:
                    client.login(self.username, self._password)
                client.send_message(email, from_addr=self.from_address, to_addrs=recipients)
        except smtplib.SMTPAuthenticationError:
            raise ChannelDeliveryError("The mail server rejected the configured credentials.") from None
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            raise ChannelDeliveryError("The mail server refused the message.") from None
        except (TimeoutError, socket.timeout):
            raise DeliveryTimeoutError("The mail server did not respond in time.") from None
        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, ConnectionError, OSError, ssl.SSLError):
            raise ChannelDeliveryError("Could not connect to the mail server.") from None
        except smtplib.SMTPException:
            raise ChannelDeliveryError("The mail server reported an error.") from None

    def check(self) -> None:
        """Connect, negotiate TLS and log in - sends nothing."""
        try:
            if self.use_ssl:
                client = self._smtp_ssl(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
            else:
                client = self._smtp(self.host, self.port, timeout=self.timeout)
            with client:
                if self.use_tls and not self.use_ssl:
                    client.starttls(context=ssl.create_default_context())
                if self.username:
                    client.login(self.username, self._password)
                client.noop()
        except smtplib.SMTPAuthenticationError:
            raise ChannelDeliveryError("The mail server rejected the configured credentials.") from None
        except (TimeoutError, socket.timeout):
            raise DeliveryTimeoutError("The mail server did not respond in time.") from None
        except (smtplib.SMTPException, OSError, ssl.SSLError):
            raise ChannelDeliveryError("Could not connect to the mail server.") from None


def build(settings: Any) -> SmtpMailDriver:
    return SmtpMailDriver(
        host=settings.MAIL_HOST, port=settings.MAIL_PORT, from_address=settings.MAIL_FROM_ADDRESS.strip(),
        from_name=settings.MAIL_FROM_NAME.strip(), username=settings.MAIL_USERNAME,
        password=settings.MAIL_PASSWORD.get_secret_value(), use_tls=settings.MAIL_USE_TLS, use_ssl=settings.MAIL_USE_SSL,
        timeout=settings.MAIL_TIMEOUT, max_attachment_size=settings.MAIL_MAX_ATTACHMENT_SIZE,
    )
