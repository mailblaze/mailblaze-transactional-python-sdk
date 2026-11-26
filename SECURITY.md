# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |

Security fixes are released for the latest 0.1.x version.

## Reporting a vulnerability

Report vulnerabilities privately to support@mailblaze.com. Do not open a public GitHub issue for a security problem. Do not include API keys, message content or customer data in the report.

## How this package handles the API key

This package does not read environment variables. You pass the API key to `Client()`, for example from `os.environ["MAILBLAZE_API_KEY"]` or a secrets manager. The key is sent only in the `Authorization` header, never in the URL. It is not included in `repr()` of the client, exception messages or log records, and the client cannot be pickled. When the HTTP layer fails, the original exception is replaced by a stand-in whose text has the key removed.

TLS certificates are always verified, and there is no option to turn verification off. Redirects are never followed.

## Sending safely

A timeout on a send does not mean the email failed. The API may already have accepted it. This package never retries a send, because the API has no idempotency key and a retry could send the email twice. Check `client.emails.list()` before sending the same email again.

## Releases

Releases are published to PyPI from GitHub Actions with Trusted Publishing, without long-lived API tokens, and include attestations.
