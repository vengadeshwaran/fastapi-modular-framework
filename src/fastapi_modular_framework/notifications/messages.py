"""Channel message types with validation (mail, sms, push).

Nothing here sends anything; these are validated value objects built from what a
notification's ``to_<channel>`` returns (a message object or a plain ``dict``).
"""

from dataclasses import dataclass, field
import re
from typing import Any

from email_validator import EmailNotValidError, validate_email

from fastapi_modular_framework.notifications.exceptions import AttachmentError, InvalidNotificationError, InvalidRecipientError

MAX_SUBJECT_LENGTH = 255
MAX_BODY_LENGTH = 1_000_000
MAX_ADDRESSES = 50
E164 = re.compile(r"\+[1-9][0-9]{6,14}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def validate_email_address(value: Any) -> str:
    """Return the normalised address; rejects non-strings, header injection and bad syntax."""
    if not isinstance(value, str) or not value.strip() or "\r" in value or "\n" in value or len(value) > 320:
        raise InvalidRecipientError("The email address is not valid.")
    try:
        return validate_email(value.strip(), check_deliverability=False).normalized
    except EmailNotValidError:
        raise InvalidRecipientError("The email address is not valid.") from None


def validate_phone_number(value: Any) -> str:
    """E.164 only (``+14155550123``); spaces, dashes and parentheses are stripped first."""
    if not isinstance(value, str):
        raise InvalidRecipientError("The phone number must be a string in international format (+14155550123).")
    cleaned = re.sub(r"[\s\-().]", "", value)
    if not E164.fullmatch(cleaned):
        raise InvalidRecipientError("The phone number must be in international E.164 format, e.g. +14155550123.")
    return cleaned


def _header_text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidNotificationError(f"The {label} must be a non-empty string.")
    if _CONTROL.search(value):
        raise InvalidNotificationError(f"The {label} must not contain control characters or line breaks.")
    if len(value) > limit:
        raise InvalidNotificationError(f"The {label} is longer than {limit} characters.")
    return value.strip()


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes = field(repr=False)
    content_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        name = self.filename if isinstance(self.filename, str) else ""
        if not name or _CONTROL.search(name) or "/" in name or "\\" in name or name in (".", "..") or len(name) > 255:
            raise AttachmentError("An attachment filename must be a plain file name (no paths or control characters).")
        if not isinstance(self.content, (bytes, bytearray)):
            raise AttachmentError("Attachment content must be bytes (files are never read from paths).")
        if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+\-]*/[a-z0-9][a-z0-9!#$&^_.+\-]*", str(self.content_type).lower()):
            raise AttachmentError("The attachment content type is not valid.")


@dataclass(frozen=True)
class MailMessage:
    """Validated email content. ``to`` is set from the recipient; cc/bcc are optional extras."""

    subject: str
    body: str = ""  # plain text
    html: str | None = None
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    reply_to: str | None = None
    attachments: tuple[Attachment, ...] = ()
    template: str | None = None  # rendered by the manager before delivery
    context: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_value(cls, value: Any) -> "MailMessage":
        if isinstance(value, MailMessage):
            message = value
        elif isinstance(value, dict):
            unknown = set(value) - {"subject", "body", "html", "cc", "bcc", "reply_to", "attachments", "template", "context"}
            if unknown:
                raise InvalidNotificationError(f"Unknown mail message field(s): {', '.join(sorted(map(str, unknown)))}.")
            message = cls(
                subject=value.get("subject", ""), body=value.get("body", "") or "", html=value.get("html"),
                cc=tuple(value.get("cc") or ()), bcc=tuple(value.get("bcc") or ()), reply_to=value.get("reply_to"),
                attachments=tuple(a if isinstance(a, Attachment) else Attachment(**a) for a in (value.get("attachments") or ())),
                template=value.get("template"), context=dict(value.get("context") or {}),
            )
        else:
            raise InvalidNotificationError("to_mail() must return a MailMessage or a dict.")
        return message.validated()

    def validated(self) -> "MailMessage":
        subject = _header_text(self.subject, "mail subject", MAX_SUBJECT_LENGTH)
        if not isinstance(self.body, str) or (self.html is not None and not isinstance(self.html, str)):
            raise InvalidNotificationError("The mail body and html must be strings.")
        if not self.body and not self.html and not self.template:
            raise InvalidNotificationError("A mail message needs a body, html or template.")
        if len(self.body) > MAX_BODY_LENGTH or len(self.html or "") > MAX_BODY_LENGTH:
            raise InvalidNotificationError("The mail body is too large.")
        for group in (self.cc, self.bcc):
            if len(group) > MAX_ADDRESSES:
                raise InvalidNotificationError(f"At most {MAX_ADDRESSES} cc/bcc addresses are allowed.")
        reply_to = validate_email_address(self.reply_to) if self.reply_to else None
        if self.template is not None and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_\-./]{0,99}", self.template):
            raise InvalidNotificationError("The mail template name is not valid.")
        return MailMessage(
            subject=subject, body=self.body, html=self.html,
            cc=tuple(validate_email_address(a) for a in self.cc), bcc=tuple(validate_email_address(a) for a in self.bcc),
            reply_to=reply_to, attachments=self.attachments, template=self.template, context=self.context,
        )


@dataclass(frozen=True)
class SmsMessage:
    to: str
    body: str = field(repr=False)

    @classmethod
    def from_value(cls, value: Any, *, to: str, max_length: int) -> "SmsMessage":
        text = value.get("body") if isinstance(value, dict) else value.body if isinstance(value, SmsMessage) else value
        if isinstance(value, dict) and set(value) - {"body"}:
            raise InvalidNotificationError("to_sms() may only return {'body': ...}, an SmsMessage or a string.")
        if not isinstance(text, str) or not text.strip():
            raise InvalidNotificationError("An SMS message needs a non-empty text body.")
        if "\x00" in text:
            raise InvalidNotificationError("The SMS body must not contain NUL characters.")
        if len(text) > max_length:
            raise InvalidNotificationError(f"The SMS body is longer than the limit of {max_length} characters.")
        return cls(to=validate_phone_number(to), body=text.strip())


@dataclass(frozen=True)
class PushMessage:
    title: str
    body: str
    data: dict[str, str] = field(default_factory=dict, repr=False)
    android: dict[str, Any] = field(default_factory=dict, repr=False)  # platform-specific options (passed to the provider)
    ios: dict[str, Any] = field(default_factory=dict, repr=False)
    web: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_value(cls, value: Any) -> "PushMessage":
        if isinstance(value, PushMessage):
            message = value
        elif isinstance(value, dict):
            unknown = set(value) - {"title", "body", "data", "android", "ios", "web"}
            if unknown:
                raise InvalidNotificationError(f"Unknown push message field(s): {', '.join(sorted(map(str, unknown)))}.")
            message = cls(
                title=value.get("title", ""), body=value.get("body", ""), data=dict(value.get("data") or {}),
                android=dict(value.get("android") or {}), ios=dict(value.get("ios") or {}), web=dict(value.get("web") or {}),
            )
        else:
            raise InvalidNotificationError("to_push() must return a PushMessage or a dict.")
        for label, text, limit in (("title", message.title, 200), ("body", message.body, 4000)):
            if not isinstance(text, str) or not text.strip() or len(text) > limit:
                raise InvalidNotificationError(f"The push {label} must be a non-empty string of at most {limit} characters.")
        if len(message.data) > 50 or not all(isinstance(k, str) and isinstance(v, str) and k for k, v in message.data.items()):
            raise InvalidNotificationError("Push data must be at most 50 string keys with string values.")
        return message


def normalize_device_tokens(value: Any) -> list[str]:
    """One or several device tokens (strings, or dicts with a ``token``); duplicates removed."""
    items = [value] if isinstance(value, (str, dict)) else list(value or [])
    tokens: list[str] = []
    for item in items:
        token = item.get("token") if isinstance(item, dict) else item
        if not isinstance(token, str) or not 8 <= len(token) <= 4096 or _CONTROL.search(token) or " " in token:
            raise InvalidRecipientError("A device token is not valid.")
        if token not in tokens:
            tokens.append(token)
    if not tokens:
        raise InvalidRecipientError("The recipient has no device tokens.")
    if len(tokens) > 500:
        raise InvalidRecipientError("At most 500 device tokens are allowed per notification.")
    return tokens
