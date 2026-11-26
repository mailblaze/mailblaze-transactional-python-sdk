"""Mail Blaze transactional email.

Send an email::

    import os
    from mailblaze_transactional import Client, Email

    with Client(os.environ["MAILBLAZE_API_KEY"]) as client:
        result = client.emails.send(
            Email()
            .to("jane@example.com", "Jane Doe")
            .from_("billing@example.com", "Acme")
            .subject("Your receipt")
            .html("<p>Thanks for your order.</p>")
        )
        print(result.email_uid)
"""

from __future__ import annotations

import logging

from ._attachment import MAX_ATTACHMENT_ENCODED_BYTES, Attachment
from ._client import DEFAULT_BASE_URL, DEFAULT_TIMEOUT, Client, Emails
from ._email import Email, MergeTagValue
from ._version import __version__
from .errors import (
    ApiError,
    AuthenticationError,
    ConfigurationError,
    DomainNotVerifiedError,
    MailBlazeError,
    NotFoundError,
    QuotaError,
    SendFailedError,
    TransportError,
    TransportErrorReason,
    UnconfirmedSendError,
    ValidationError,
)
from .models import EmailPage, EmailRecord, EmailSummary, SendResult, StoredAttachment
from .transport import HttpRequest, HttpResponse, StdlibTransport, Transport

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "MAX_ATTACHMENT_ENCODED_BYTES",
    "ApiError",
    "Attachment",
    "AuthenticationError",
    "Client",
    "ConfigurationError",
    "DomainNotVerifiedError",
    "Email",
    "EmailPage",
    "EmailRecord",
    "EmailSummary",
    "Emails",
    "HttpRequest",
    "HttpResponse",
    "MailBlazeError",
    "MergeTagValue",
    "NotFoundError",
    "QuotaError",
    "SendFailedError",
    "SendResult",
    "StdlibTransport",
    "StoredAttachment",
    "Transport",
    "TransportError",
    "TransportErrorReason",
    "UnconfirmedSendError",
    "ValidationError",
    "__version__",
]

logging.getLogger("mailblaze_transactional").addHandler(logging.NullHandler())
