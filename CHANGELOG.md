# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-11-26

### Added

- `Client` for the Mail Blaze transactional API with `client.emails.send()`, `list()`, `get()` and `attachments()`.
- Immutable `Email` builder: `to()`, `from_()`, `subject()`, `html()`, `text()`, `template_id()`, `merge_tags()`, `reply_to()`, `cc()`, `bcc()`, `category()`, `send_at()` and `attach()`.
- `Attachment.from_bytes()` and `Attachment.from_path()`, with the 10 MiB encoded size limit checked before the request.
- Input validation before any request for addresses, single-line header values, merge tag names and values, attachment filenames and UTF-8 text.
- Typed exceptions mapped from Mail Blaze error codes, `TransportError` reasons, and `UnconfirmedSendError` for a send whose response could not be read.
- Bounded retries for GET requests. Sends are never retried.
- Built-in transport on the standard library with TLS verification, no redirects, connection reuse, a 10 second default timeout and a 16 MiB response limit, plus a `Transport` protocol for custom transports.
- API key redaction in `repr()`, exceptions, traceback locals and logs.
- Frozen dataclass responses and `py.typed`.

[Unreleased]: https://github.com/mailblaze/mailblaze-transactional-python-sdk/compare/0.1.0...HEAD
[0.1.0]: https://github.com/mailblaze/mailblaze-transactional-python-sdk/releases/tag/0.1.0
