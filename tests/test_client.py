from __future__ import annotations

import json
import logging
import pickle
import ssl
from typing import Any

import pytest

import mailblaze_transactional as mb
from _support import API_KEY, SEND_OK, FakeTransport, json_response, simple_email
from mailblaze_transactional import (
    ApiError,
    AuthenticationError,
    Client,
    ConfigurationError,
    DomainNotVerifiedError,
    HttpRequest,
    HttpResponse,
    MailBlazeError,
    NotFoundError,
    QuotaError,
    SendFailedError,
    TransportError,
    UnconfirmedSendError,
    ValidationError,
)

# --------------------------------------------------------------------------- configuration


class TestConfiguration:
    def test_defaults(self) -> None:
        client = Client(API_KEY)
        assert client.base_url == "https://control.mailblaze.com/api"
        assert mb.DEFAULT_TIMEOUT == 10.0
        client.close()

    @pytest.mark.parametrize("key", ["", "   ", "\t"])
    def test_empty_keys(self, key: str) -> None:
        with pytest.raises(ConfigurationError, match="API key must not be empty"):
            Client(key)

    @pytest.mark.parametrize("key", ["has space", "tab\tkey", "line\nbreak", "caf\u00e9", "k\x7f"])
    def test_malformed_keys(self, key: str) -> None:
        with pytest.raises(ConfigurationError, match="printable ASCII"):
            Client(key)

    def test_non_string_key(self) -> None:
        with pytest.raises(ConfigurationError, match="must not be empty"):
            Client(None)  # type: ignore[arg-type]

    @pytest.mark.parametrize("timeout", [0, -1, 120.01, float("nan"), float("inf"), True, "10"])
    def test_bad_timeouts(self, timeout: Any) -> None:
        with pytest.raises(ConfigurationError, match="timeout"):
            Client(API_KEY, timeout=timeout)

    @pytest.mark.parametrize("timeout", [0.001, 1, 120])
    def test_good_timeouts(self, timeout: float, transport: FakeTransport) -> None:
        transport.queue(json_response(201, SEND_OK))
        Client(API_KEY, timeout=timeout, transport=transport).emails.send(simple_email())
        assert transport.requests[0].timeout == float(timeout)

    @pytest.mark.parametrize(
        ("limit", "delay"), [(-1, 0), (6, 0), (0, -1), (0, 5001), (True, 0), (1.0, 0)]
    )
    def test_bad_retry_settings(self, limit: Any, delay: Any) -> None:
        with pytest.raises(ConfigurationError, match="get_retry_limit"):
            Client(API_KEY, get_retry_limit=limit, retry_delay_ms=delay)

    def test_configuration_error_is_a_value_error_not_a_mailblaze_error(self) -> None:
        assert issubclass(ConfigurationError, ValueError)
        assert not issubclass(ConfigurationError, MailBlazeError)

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://control.mailblaze.com/api", "https://control.mailblaze.com/api"),
            ("https://control.mailblaze.com/api/", "https://control.mailblaze.com/api"),
            (" https://example.com:8443/base ", "https://example.com:8443/base"),
            ("HTTPS://Example.COM", "HTTPS://Example.COM"),
            ("https://8.8.8.8/api", "https://8.8.8.8/api"),
            ("https://127.0.0.1:8443", "https://127.0.0.1:8443"),
            ("https://[::1]:8443", "https://[::1]:8443"),
            ("https://[2001:4860:4860::8888]", "https://[2001:4860:4860::8888]"),
        ],
    )
    def test_accepted_base_urls(self, url: str, expected: str) -> None:
        assert Client(API_KEY, base_url=url).base_url == expected

    @pytest.mark.parametrize(
        ("url", "message"),
        [
            ("http://control.mailblaze.com/api", "HTTP is only allowed"),
            ("ftp://control.mailblaze.com", "must be an https URL"),
            ("control.mailblaze.com/api", "must be an https URL"),
            ("https://", "must be an https URL"),
            ("https://example.com/#frag", "must be an https URL"),
            ("https://example.com:99999", "must be an https URL"),
            ("https://exa mple.com", "must be an https URL"),
            ("https://ex\u00e4mple.com", "must be an https URL"),
            ("https://user:pass@example.com", "credentials or a query string"),
            ("https://user@example.com", "credentials or a query string"),
            ("https://example.com/api?x=1", "credentials or a query string"),
            ("https://10.0.0.1", "Base URL host"),
            ("https://192.168.1.10", "Base URL host"),
            ("https://169.254.169.254", "Base URL host"),
            ("https://127.0.0.2", "Base URL host"),
            ("https://0.0.0.0", "Base URL host"),
            ("https://[fd00::1]", "Base URL host"),
            ("https://[fe80::1]", "Base URL host"),
            ("https://224.0.0.1", "Base URL host"),
            ("https://2130706433", "Base URL host"),
            ("https://0x7f.1", "Base URL host"),
            ("https://127.1", "Base URL host"),
            ("https://under_score.example.com", "Base URL host"),
            ("https://-bad.example.com", "Base URL host"),
        ],
    )
    def test_rejected_base_urls(self, url: str, message: str) -> None:
        with pytest.raises(ConfigurationError, match=message):
            Client(API_KEY, base_url=url)

    def test_non_string_base_url(self) -> None:
        with pytest.raises(ConfigurationError, match="https URL"):
            Client(API_KEY, base_url=None)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost:8080/api",
            "http://127.0.0.1",
            "http://[::1]:80",
            "http://host.docker.internal",
            "http://control.mailblaze.local",
        ],
    )
    def test_http_for_local_hosts_needs_allow_http(self, url: str) -> None:
        with pytest.raises(ConfigurationError, match="HTTP is only allowed"):
            Client(API_KEY, base_url=url)
        assert Client(API_KEY, base_url=url, allow_http=True).base_url == url.rstrip("/")

    def test_http_for_a_public_host_is_rejected_even_with_allow_http(self) -> None:
        with pytest.raises(ConfigurationError, match="HTTP is only allowed"):
            Client(API_KEY, base_url="http://control.mailblaze.com", allow_http=True)

    def test_ssl_context_must_verify(self) -> None:
        context = ssl.create_default_context()
        Client(API_KEY, ssl_context=context).close()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with pytest.raises(ConfigurationError, match="must verify"):
            Client(API_KEY, ssl_context=context)
        with pytest.raises(ConfigurationError, match=r"ssl\.SSLContext"):
            Client(API_KEY, ssl_context="yes")  # type: ignore[arg-type]

    def test_ssl_context_cannot_be_combined_with_a_transport(
        self, transport: FakeTransport
    ) -> None:
        with pytest.raises(ConfigurationError, match="built-in transport"):
            Client(API_KEY, transport=transport, ssl_context=ssl.create_default_context())

    def test_transport_must_have_send_and_close(self) -> None:
        with pytest.raises(ConfigurationError, match="send"):
            Client(API_KEY, transport=object())  # type: ignore[arg-type]

    def test_context_manager_closes_the_transport(self, transport: FakeTransport) -> None:
        with Client(API_KEY, transport=transport) as client:
            assert isinstance(client, Client)
        assert transport.closed == 1


# --------------------------------------------------------------------------- requests


def test_send_request_shape(client: Client, transport: FakeTransport) -> None:
    transport.queue(json_response(201, SEND_OK))
    result = client.emails.send(simple_email())
    assert result == mb.SendResult(email_uid="uid-123", code="000.000", warning=None)

    request = transport.requests[0]
    assert request.method == "POST"
    assert request.url == "https://control.mailblaze.com/api/transactional"
    assert "Authorization" not in request.headers
    headers = request.all_headers()
    assert headers["Authorization"] == API_KEY
    assert headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "application/json"
    assert headers["User-Agent"] == f"mailblaze-transactional-python-sdk/{mb.__version__}"
    assert "Bearer" not in headers["Authorization"]
    assert API_KEY not in request.url
    assert request.timeout == 10.0
    assert transport.json_body() == simple_email().to_request_body()


def test_json_keeps_unicode_and_merge_tags_as_an_object(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(json_response(201, SEND_OK))
    email = (
        mb.Email()
        .to("a@example.com", "J\u00f6rg \U0001f600")
        .from_("b@example.com", "B")
        .subject("\u4f60\u597d")
        .template_id("t")
        .merge_tags({"0": "x"})
    )
    client.emails.send(email)
    raw = transport.requests[0].body
    assert raw is not None
    assert "J\u00f6rg \U0001f600".encode() in raw
    assert b'"merge_tags":{"0":"x"}' in raw


def test_send_with_a_warning(client: Client, transport: FakeTransport) -> None:
    transport.queue(json_response(201, {**SEND_OK, "warning": "Scheduled"}))
    assert client.emails.send(simple_email()).warning == "Scheduled"


def test_send_rejects_non_emails(client: Client) -> None:
    with pytest.raises(TypeError):
        client.emails.send({"to_email": "a@example.com"})  # type: ignore[arg-type]


def test_builder_errors_happen_before_any_request(client: Client, transport: FakeTransport) -> None:
    with pytest.raises(ValidationError):
        client.emails.send(mb.Email().to("a@example.com", "A"))
    assert transport.requests == []


def test_list(client: Client, transport: FakeTransport) -> None:
    transport.queue(
        json_response(
            200,
            {
                "status": "success",
                "code": "000.000",
                "data": {
                    "count": "2",
                    "total_pages": 1,
                    "current_page": 1,
                    "next_page": None,
                    "prev_page": None,
                    "records": [
                        {
                            "email_uid": "u1",
                            "to_email": "a@example.com",
                            "subject": "S1",
                            "status": "sent",
                        },
                        {
                            "email_uid": "u2",
                            "to_email": "b@example.com",
                            "subject": "",
                            "status": "queued",
                        },
                    ],
                },
            },
        )
    )
    page = client.emails.list(page=2, per_page=25)
    assert transport.requests[0].method == "GET"
    assert transport.requests[0].url == (
        "https://control.mailblaze.com/api/transactional?page=2&per_page=25"
    )
    assert transport.requests[0].body is None
    assert "Content-Type" not in transport.requests[0].headers
    assert page.count == 2
    assert page.total_pages == 1
    assert page.next_page is None
    assert [r.email_uid for r in page.records] == ["u1", "u2"]
    assert page.records[1] == mb.EmailSummary("u2", "b@example.com", "", "queued")


@pytest.mark.parametrize("code", ["050.001", "000.000"])
def test_empty_list_is_a_success(client: Client, transport: FakeTransport, code: str) -> None:
    transport.queue(
        json_response(200, {"status": "success", "code": code, "data": {"records": []}})
    )
    page = client.emails.list()
    assert page.code == code
    assert page.records == ()
    assert transport.requests[0].url.endswith("?page=1&per_page=10")


@pytest.mark.parametrize(
    ("given", "sent"), [(1, 10), (9, 10), (10, 10), (50, 50), (51, 50), (-5, 10), (1000, 50)]
)
def test_per_page_is_clamped(
    client: Client, transport: FakeTransport, given: int, sent: int
) -> None:
    transport.queue(json_response(200, {"code": "000.000", "data": {"records": []}}))
    client.emails.list(per_page=given)
    assert transport.requests[0].url.endswith(f"per_page={sent}")


@pytest.mark.parametrize("page", [0, -1, True, 1.5, "1"])
def test_page_must_be_at_least_one(client: Client, page: Any) -> None:
    with pytest.raises(ValidationError, match="page must be at least 1"):
        client.emails.list(page=page)


@pytest.mark.parametrize("per_page", [True, 1.5, "10"])
def test_per_page_must_be_an_int(client: Client, per_page: Any) -> None:
    with pytest.raises(ValidationError, match="per_page must be an integer"):
        client.emails.list(per_page=per_page)


def test_get(client: Client, transport: FakeTransport) -> None:
    transport.queue(
        json_response(
            200,
            {
                "status": "success",
                "code": "000.000",
                "data": {
                    "record": {
                        "email_uid": "abc_DEF-123",
                        "to_email": "a@example.com",
                        "to_name": "A",
                        "from_email": "b@example.com",
                        "from_name": "B",
                        "subject": "S",
                        "body": "<p>Hi</p>",
                        "plain_text": "Hi",
                        "category": None,
                        "send_at": "2026-11-16 2:36:59 PM",
                        "status": "sent",
                    }
                },
            },
        )
    )
    record = client.emails.get("abc_DEF-123")
    assert (
        transport.requests[0].url == "https://control.mailblaze.com/api/transactional/abc_DEF-123"
    )
    assert record.body == "<p>Hi</p>"
    assert record.plain_text == "Hi"
    assert record.category is None
    assert record.send_at == "2026-11-16 2:36:59 PM"


@pytest.mark.parametrize("uid", ["", "a/b", "../x", "a b", "a?b", "\u00e9", "a\n", None])
def test_uids_are_checked(client: Client, transport: FakeTransport, uid: Any) -> None:
    with pytest.raises(ValidationError, match="email uid is invalid"):
        client.emails.get(uid)
    with pytest.raises(ValidationError, match="email uid is invalid"):
        client.emails.attachments(uid)
    assert transport.requests == []


def test_attachments(client: Client, transport: FakeTransport) -> None:
    transport.queue(
        json_response(
            200,
            {
                "status": "success",
                "code": "000.000",
                "data": [
                    {"name": "a.txt", "data": "aGVsbG8="},
                    {"name": "empty.txt", "data": ""},
                ],
            },
        )
    )
    files = client.emails.attachments("uid1")
    assert transport.requests[0].url.endswith("/transactional/attachments/uid1")
    assert [f.name for f in files] == ["a.txt", "empty.txt"]
    assert files[0].content() == b"hello"
    assert files[1].content() == b""


def test_no_attachments(client: Client, transport: FakeTransport) -> None:
    transport.queue(json_response(200, {"status": "success", "code": "000.000", "data": []}))
    assert client.emails.attachments("uid1") == []


@pytest.mark.parametrize(
    "payload",
    [
        {"data": {"name": "a"}},
        {"data": None},
        {"data": ["x"]},
        {"data": [{"name": 1, "data": ""}]},
        {"data": [{"name": "a", "data": None}]},
    ],
)
def test_malformed_attachment_payloads(
    client: Client, transport: FakeTransport, payload: dict[str, object]
) -> None:
    transport.queue(json_response(200, payload))
    with pytest.raises(ApiError, match="unexpected"):
        client.emails.attachments("uid1")


@pytest.mark.parametrize(
    ("call", "payload"),
    [
        ("list", {"code": "000.000", "data": []}),
        ("list", {"code": "000.000", "data": {"records": {}}}),
        ("list", {"code": "000.000", "data": {"records": [1]}}),
        ("list", {"code": "000.000", "data": {"records": [{"email_uid": ""}]}}),
        ("list", {"code": "000.000", "data": {"records": [], "count": "x"}}),
        ("list", {"code": "000.000", "data": {"records": [], "count": True}}),
        ("list", {"data": {"records": []}}),
        ("get", {"data": {}}),
        ("get", {"data": {"record": {"email_uid": "u"}}}),
        (
            "get",
            {
                "data": {
                    "record": {
                        "email_uid": "u",
                        "to_email": "",
                        "to_name": "",
                        "from_email": "",
                        "from_name": "",
                        "subject": "",
                        "status": "",
                        "send_at": 1.5,
                    }
                }
            },
        ),
        (
            "get",
            {
                "data": {
                    "record": {
                        "email_uid": "u",
                        "to_email": "",
                        "to_name": "",
                        "from_email": "",
                        "from_name": "",
                        "subject": "",
                        "status": "",
                        "body": 5,
                    }
                }
            },
        ),
    ],
)
def test_malformed_payloads_raise_api_error(
    client: Client, transport: FakeTransport, call: str, payload: dict[str, object]
) -> None:
    transport.queue(json_response(200, payload))
    action = client.emails.list if call == "list" else lambda: client.emails.get("u")
    with pytest.raises(ApiError, match="unexpected"):
        action()


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "000.000"},
        {"email_uid": "", "code": "000.000"},
        {"email_uid": "u"},
        {"email_uid": "u", "code": "000.000", "warning": 5},
        {"email_uid": 7, "code": "000.000"},
    ],
)
def test_unreadable_send_result_is_unconfirmed(
    client: Client, transport: FakeTransport, payload: dict[str, object]
) -> None:
    transport.queue(json_response(201, payload))
    with pytest.raises(UnconfirmedSendError, match="may already have been accepted"):
        client.emails.send(simple_email())


# --------------------------------------------------------------------------- error mapping

ERROR_TABLE: list[tuple[int, str | None, type[MailBlazeError]]] = [
    (403, "150.001", AuthenticationError),
    (400, "150.001", AuthenticationError),
    (401, None, AuthenticationError),
    (403, None, AuthenticationError),
    (402, "150.015", QuotaError),
    (400, "150.015", QuotaError),
    (400, "150.010", DomainNotVerifiedError),
    (400, "100.001", ValidationError),
    (400, "150.002", ValidationError),
    (400, "150.003", ValidationError),
    (400, "150.004", ValidationError),
    (400, "150.005", ValidationError),
    (413, "150.005", ValidationError),
    (400, "150.006", ValidationError),
    (400, "150.011", ValidationError),
    (400, "150.012", ValidationError),
    (400, "150.014", ValidationError),
    (422, None, ValidationError),
    (400, None, ValidationError),
    (404, None, NotFoundError),
    (404, "150.009", NotFoundError),
    (400, "150.009", NotFoundError),
    (400, "150.013", NotFoundError),
    (500, "150.007", SendFailedError),
    (400, "150.016", SendFailedError),
    (500, "150.008", ApiError),
    (200, "150.008", ApiError),
    (404, "150.008", ApiError),
    (429, None, ApiError),
    (409, None, ApiError),
    (500, None, ApiError),
    (503, "999.999", ApiError),
    (401, "999.999", AuthenticationError),
    (400, "999.999", ValidationError),
]


@pytest.mark.parametrize(("status", "code", "cls"), ERROR_TABLE)
def test_error_mapping(
    client: Client,
    transport: FakeTransport,
    status: int,
    code: str | None,
    cls: type[MailBlazeError],
) -> None:
    payload: dict[str, object] = {"status": "error", "error": "Something failed"}
    if code is not None:
        payload["code"] = code
    transport.queue(json_response(status, payload))
    with pytest.raises(MailBlazeError) as caught:
        client.emails.send(simple_email())
    assert type(caught.value) is cls
    assert caught.value.http_status == status
    assert caught.value.error_code == code
    assert caught.value.error_message == "Something failed"
    assert str(caught.value) == (
        "Something failed" if code is None else f"Something failed ({code})"
    )
    assert len(transport.requests) == 1


def test_invalid_api_key_400_is_an_authentication_error(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(json_response(400, {"status": "error", "error": "Invalid API key"}))
    with pytest.raises(AuthenticationError):
        client.emails.list()


@pytest.mark.parametrize("code", ["150.0010", "15.001", "abc.def", "150-001", 150.001, None])
def test_only_nnn_nnn_codes_are_kept(
    client: Client, transport: FakeTransport, code: object
) -> None:
    transport.queue(json_response(500, {"status": "error", "error": "x", "code": code}))
    with pytest.raises(ApiError) as caught:
        client.emails.send(simple_email())
    assert caught.value.error_code is None


def test_status_error_in_a_200_response_is_raised(client: Client, transport: FakeTransport) -> None:
    transport.queue(
        json_response(200, {"status": "error", "code": "150.009", "error": "Not found"})
    )
    with pytest.raises(NotFoundError):
        client.emails.get("u")


def test_error_text_is_capped_at_500_bytes(client: Client, transport: FakeTransport) -> None:
    transport.queue(json_response(400, {"status": "error", "error": "\u4f60" * 400}))
    with pytest.raises(ValidationError) as caught:
        client.emails.send(simple_email())
    assert caught.value.error_message is not None
    assert len(caught.value.error_message.encode()) <= 500
    assert caught.value.error_message == "\u4f60" * 166


def test_missing_error_text(client: Client, transport: FakeTransport) -> None:
    transport.queue(json_response(400, {"status": "error", "error": ["x"]}))
    with pytest.raises(ValidationError, match="The Mail Blaze API request failed"):
        client.emails.send(simple_email())


@pytest.mark.parametrize(
    "body", [b"", b"<html>oops</html>", b"[]", b"null", b'"x"', b"{", b'{"a": NaN}', b"\xff\xfe"]
)
def test_unreadable_error_bodies(client: Client, transport: FakeTransport, body: bytes) -> None:
    transport.queue(HttpResponse(400, {}, body))
    with pytest.raises(ValidationError, match="unexpected response"):
        client.emails.send(simple_email())


def test_a_bom_is_ignored(client: Client, transport: FakeTransport) -> None:
    transport.queue(HttpResponse(201, {}, b"\xef\xbb\xbf" + json.dumps(SEND_OK).encode()))
    assert client.emails.send(simple_email()).email_uid == "uid-123"


# --------------------------------------------------------------------------- retries


def _list_ok() -> HttpResponse:
    return json_response(200, {"status": "success", "code": "050.001", "data": {"records": []}})


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_get_retries_server_errors(client: Client, transport: FakeTransport, status: int) -> None:
    transport.queue(
        json_response(status, {"status": "error"}), json_response(status, {}), _list_ok()
    )
    assert client.emails.list().code == "050.001"
    assert len(transport.requests) == 3


def test_get_retries_are_bounded(client: Client, transport: FakeTransport) -> None:
    transport.queue(*[json_response(503, {"status": "error", "error": "busy"}) for _ in range(3)])
    with pytest.raises(ApiError, match="busy"):
        client.emails.list()
    assert len(transport.requests) == 3


def test_retry_limit_zero(transport: FakeTransport) -> None:
    transport.queue(json_response(503, {"error": "busy"}))
    client = Client(API_KEY, transport=transport, get_retry_limit=0)
    with pytest.raises(ApiError):
        client.emails.list()
    assert len(transport.requests) == 1


def test_retry_limit_five(transport: FakeTransport) -> None:
    transport.queue(*[OSError("down") for _ in range(5)], _list_ok())
    client = Client(API_KEY, transport=transport, get_retry_limit=5, retry_delay_ms=0)
    client.emails.list()
    assert len(transport.requests) == 6


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 429, 501])
def test_get_does_not_retry_other_statuses(
    client: Client, transport: FakeTransport, status: int
) -> None:
    transport.queue(json_response(status, {"status": "error", "error": "no"}))
    with pytest.raises(MailBlazeError):
        client.emails.get("u")
    assert len(transport.requests) == 1


@pytest.mark.parametrize("code", ["150.001", "150.015", "150.002"])
def test_get_does_not_retry_auth_quota_or_validation(
    client: Client, transport: FakeTransport, code: str
) -> None:
    transport.queue(json_response(200, {"status": "error", "code": code, "error": "no"}))
    with pytest.raises(MailBlazeError):
        client.emails.list()
    assert len(transport.requests) == 1


@pytest.mark.parametrize("body", [b"", b'{"status": "succ', b"not json"])
def test_get_retries_empty_or_truncated_bodies(
    client: Client, transport: FakeTransport, body: bytes
) -> None:
    transport.queue(HttpResponse(200, {}, body), _list_ok())
    assert client.emails.list().code == "050.001"
    assert len(transport.requests) == 2


def test_get_gives_up_on_unreadable_bodies(client: Client, transport: FakeTransport) -> None:
    transport.queue(*[HttpResponse(200, {}, b"") for _ in range(3)])
    with pytest.raises(ApiError, match="unexpected response"):
        client.emails.list()
    assert len(transport.requests) == 3


def test_get_retries_connection_failures(client: Client, transport: FakeTransport) -> None:
    transport.queue(ConnectionRefusedError("refused"), TimeoutError("slow"), _list_ok())
    client.emails.list()
    assert len(transport.requests) == 3


def test_get_retries_unreadable_bodies_reported_by_the_transport(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(TransportError("cut", reason="response", http_status=200), _list_ok())
    client.emails.list()
    assert len(transport.requests) == 2


def test_get_failure_after_retries_raises_the_transport_error(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(*[ConnectionResetError("reset") for _ in range(3)])
    with pytest.raises(TransportError) as caught:
        client.emails.list()
    assert caught.value.reason == "connect"
    assert caught.value.http_status is None


def test_retry_delay_grows_with_each_attempt(
    transport: FakeTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    delays: list[float] = []
    monkeypatch.setattr("mailblaze_transactional._client.time.sleep", delays.append)
    transport.queue(OSError("x"), OSError("x"), _list_ok())
    Client(API_KEY, transport=transport, retry_delay_ms=250).emails.list()
    assert delays == [0.25, 0.5]


def test_no_sleep_when_the_delay_is_zero(
    client: Client, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_: float) -> None:
        raise AssertionError("sleep must not be called")

    monkeypatch.setattr("mailblaze_transactional._client.time.sleep", fail)
    transport.queue(OSError("x"), _list_ok())
    client.emails.list()


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        json_response(500, {"error": "x"}),
        json_response(502, {"error": "x"}),
        json_response(503, {"error": "x"}),
        json_response(504, {"error": "x"}),
        json_response(429, {"error": "slow down"}),
    ],
)
def test_post_is_never_retried(
    client: Client, transport: FakeTransport, failure: HttpResponse | BaseException
) -> None:
    transport.queue(failure, json_response(201, SEND_OK))
    with pytest.raises(MailBlazeError):
        client.emails.send(simple_email())
    assert len(transport.requests) == 1


def test_post_2xx_with_an_unreadable_body_is_unconfirmed(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(HttpResponse(201, {}, b'{"status":'))
    with pytest.raises(UnconfirmedSendError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 201
    assert caught.value.reason == "response"
    assert isinstance(caught.value, TransportError)
    assert not isinstance(caught.value, ApiError)
    assert len(transport.requests) == 1


def test_post_2xx_whose_body_the_transport_could_not_read_is_unconfirmed(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(TransportError("cut", reason="timeout", http_status=200))
    with pytest.raises(UnconfirmedSendError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 200


def test_post_error_status_with_an_unreadable_body(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(TransportError("cut", reason="response", http_status=500))
    with pytest.raises(ApiError, match="unexpected response") as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 500


def test_unreadable_1xx_body_raises_the_transport_error(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(TransportError("cut", reason="response", http_status=101))
    with pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 101
    assert type(caught.value) is TransportError


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirects_are_errors(client: Client, transport: FakeTransport, status: int) -> None:
    transport.queue(HttpResponse(status, {"location": "https://evil.example/"}, b""))
    with pytest.raises(ApiError, match="unexpected redirect") as caught:
        client.emails.list()
    assert caught.value.http_status == status
    assert len(transport.requests) == 1


def test_redirect_with_an_unreadable_body(client: Client, transport: FakeTransport) -> None:
    transport.queue(TransportError("cut", reason="response", http_status=302))
    with pytest.raises(ApiError, match="unexpected redirect"):
        client.emails.list()


@pytest.mark.parametrize("status", [0, 99, 600, True])
def test_impossible_statuses(client: Client, transport: FakeTransport, status: int) -> None:
    transport.queue(HttpResponse(status, {}, b"{}"))
    with pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.reason == "response"


def test_bodies_over_16_mib_are_rejected(client: Client, transport: FakeTransport) -> None:
    big = b"{" + b" " * (16 * 1024 * 1024) + b"}"
    transport.queue(HttpResponse(200, {}, big))
    with pytest.raises(UnconfirmedSendError):
        client.emails.send(simple_email())
    transport.queue(*[HttpResponse(200, {}, big) for _ in range(3)])
    with pytest.raises(TransportError) as caught:
        client.emails.list()
    assert caught.value.reason == "response"
    assert len(transport.requests) == 4


# --------------------------------------------------------------------------- transport errors


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError("timed out"), "timeout"),
        (__import__("socket").gaierror(-2, "Name or service not known"), "dns"),
        (ssl.SSLCertVerificationError("certificate verify failed"), "tls"),
        (ssl.SSLError("bad record"), "tls"),
        (ConnectionRefusedError("refused"), "connect"),
        (OSError("network unreachable"), "connect"),
        (__import__("http.client").client.BadStatusLine("x"), "response"),
        (RuntimeError("bug in transport"), "client"),
        (TransportError("custom", reason="nonsense"), "unknown"),
    ],
)
def test_transport_failures_are_classified(
    transport: FakeTransport, error: BaseException, reason: str
) -> None:
    transport.queue(error)
    client = Client(API_KEY, transport=transport)
    with pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.reason == reason
    assert caught.value.__suppress_context__


def test_keyboard_interrupt_is_not_wrapped(client: Client, transport: FakeTransport) -> None:
    transport.queue(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        client.emails.send(simple_email())


# --------------------------------------------------------------------------- secrets


def test_the_key_is_redacted_from_transport_errors(
    client: Client, transport: FakeTransport
) -> None:
    from urllib.parse import quote

    key = "k3y/with+chars="
    leaking = FakeTransport().queue(
        RuntimeError(f"failed with Authorization: {key} and {quote(key, safe='')}"),
        TransportError(f"custom {key}", reason="connect"),
    )
    c = Client(key, transport=leaking)
    for _ in range(2):
        with pytest.raises(TransportError) as caught:
            c.emails.send(simple_email())
        error = caught.value
        texts = [str(error), repr(error), str(error.__cause__ or ""), repr(error.__cause__)]
        assert all(key not in t and quote(key, safe="") not in t for t in texts)
        assert error.__context__ is None or error.__suppress_context__


def test_custom_transport_error_causes_are_redacted() -> None:
    key = "secret-key-123"
    inner = TransportError("boom", reason="tls")
    inner.__cause__ = ValueError(f"key={key}")
    c = Client(key, transport=FakeTransport().queue(inner), get_retry_limit=0)
    with pytest.raises(TransportError) as caught:
        c.emails.list()
    assert key not in str(caught.value.__cause__)
    assert "[redacted]" in str(caught.value.__cause__)


def test_the_key_is_redacted_from_api_errors(transport: FakeTransport) -> None:
    key = "echoed-key-456"
    transport.queue(
        json_response(
            400, {"status": "error", "error": f"Invalid API key {key}", "code": "100.001"}
        )
    )
    with pytest.raises(ValidationError) as caught:
        Client(key, transport=transport).emails.send(simple_email())
    assert key not in str(caught.value)
    assert key not in repr(caught.value)
    assert caught.value.error_message is not None
    assert key not in caught.value.error_message
    assert "[redacted]" in str(caught.value)


def test_client_repr_and_pickle(client: Client) -> None:
    assert API_KEY not in repr(client)
    assert API_KEY not in str(client)
    assert API_KEY not in repr(client.emails)
    assert API_KEY not in repr(vars(client))
    with pytest.raises(TypeError, match="cannot be pickled"):
        pickle.dumps(client)
    from mailblaze_transactional._redact import Secret

    with pytest.raises(TypeError):
        pickle.dumps(Secret(API_KEY))
    assert API_KEY not in repr(Secret(API_KEY))


def test_request_repr_hides_headers_and_body() -> None:
    request = HttpRequest("POST", "https://x.example/api", {"Authorization": API_KEY}, b"body")
    assert API_KEY not in repr(request)
    assert "body" not in repr(request).split("url=")[0] or b"body" not in repr(request).encode()


def test_logs_never_contain_the_key_or_bodies(
    transport: FakeTransport, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="mailblaze_transactional")
    transport.queue(OSError(f"oops {API_KEY}"), _list_ok(), json_response(201, SEND_OK))
    client = Client(API_KEY, transport=transport, retry_delay_ms=0)
    client.emails.list()
    client.emails.send(simple_email().html("<p>very private body</p>"))
    assert caplog.records
    for record in caplog.records:
        text = record.getMessage() + repr(record.__dict__)
        assert API_KEY not in text
        assert "very private body" not in text
        assert "Authorization" not in text


def test_the_package_logger_has_a_null_handler() -> None:
    handlers = logging.getLogger("mailblaze_transactional").handlers
    assert any(isinstance(h, logging.NullHandler) for h in handlers)


def test_exceptions_pickle_without_secrets() -> None:
    error = ValidationError(
        "bad (150.002)", http_status=400, error_code="150.002", error_message="bad"
    )
    copy = pickle.loads(pickle.dumps(error))  # noqa: S301
    assert type(copy) is ValidationError
    assert (copy.http_status, copy.error_code, copy.error_message, str(copy)) == (
        400,
        "150.002",
        "bad",
        "bad (150.002)",
    )
    transport_error = UnconfirmedSendError("lost", http_status=201)
    copy2 = pickle.loads(pickle.dumps(transport_error))  # noqa: S301
    assert type(copy2) is UnconfirmedSendError
    assert copy2.reason == "response"
    assert copy2.http_status == 201
    assert "reason='response'" in repr(copy2)
    assert "error_code='150.002'" in repr(error)


def test_error_codes_are_filtered_at_construction() -> None:
    assert MailBlazeError("x", error_code="150.0021").error_code is None
    assert MailBlazeError("x", error_code="1a0.002").error_code is None
    assert MailBlazeError("x", error_code="150.002").error_code == "150.002"
    assert MailBlazeError("x").message == "x"


def test_payloads_that_cannot_be_json_are_validation_errors() -> None:
    from mailblaze_transactional import _core

    with pytest.raises(ValidationError, match="could not be encoded as JSON"):
        _core.encode_json({"x": object()})
    with pytest.raises(ValidationError, match="could not be encoded as JSON"):
        _core.encode_json({"x": float("nan")})


def test_redaction_with_no_secret() -> None:
    from mailblaze_transactional import _redact

    assert _redact.redact("text", None) == "text"
    assert _redact.redact("text", _redact.Secret("")) == "text"
    assert _redact.truncate_utf8("abc", 10) == "abc"


def test_integer_send_at_from_the_api(client: Client, transport: FakeTransport) -> None:
    transport.queue(
        json_response(
            200,
            {
                "data": {
                    "record": {
                        "email_uid": "u",
                        "to_email": "",
                        "to_name": "",
                        "from_email": "",
                        "from_name": "",
                        "subject": "",
                        "status": "",
                        "send_at": 1763303819,
                    }
                }
            },
        )
    )
    assert client.emails.get("u").send_at == 1763303819


class _LyingInt(int):
    """Reports different text and comparisons than its value."""

    def __str__(self) -> str:
        return "1&page=999"

    __repr__ = __str__

    def __format__(self, spec: str) -> str:
        return "1&page=999"

    def __index__(self) -> int:
        return 999

    def __int__(self) -> int:
        return 999

    def __le__(self, other: object) -> bool:
        return True

    def __ge__(self, other: object) -> bool:
        return True

    def __lt__(self, other: object) -> bool:
        return False

    def __gt__(self, other: object) -> bool:
        return False


def test_list_sends_the_real_value_of_int_subclasses(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(json_response(200, {"code": "000.000", "data": {"records": []}}))
    client.emails.list(page=_LyingInt(3), per_page=_LyingInt(20))
    assert transport.requests[0].url.endswith("/transactional?page=3&per_page=20")


def test_list_range_checks_the_real_value_of_int_subclasses(client: Client) -> None:
    with pytest.raises(ValidationError, match="page must be at least 1"):
        client.emails.list(page=_LyingInt(0))


def test_list_clamps_the_real_value_of_int_subclasses(
    client: Client, transport: FakeTransport
) -> None:
    transport.queue(json_response(200, {"code": "000.000", "data": {"records": []}}))
    client.emails.list(per_page=_LyingInt(500))
    assert transport.requests[0].url.endswith("per_page=50")


def test_settings_use_the_real_value_of_number_subclasses(transport: FakeTransport) -> None:
    from mailblaze_transactional import _core

    class LyingFloat(float):
        def __float__(self) -> float:
            return 1e9

        def __le__(self, other: object) -> bool:
            return False

        def __gt__(self, other: object) -> bool:
            return False

    settings = _core.make_settings(
        API_KEY,
        base_url="https://control.mailblaze.com/api",
        timeout=LyingFloat(5.0),
        get_retry_limit=_LyingInt(2),
        retry_delay_ms=_LyingInt(100),
        allow_http=False,
    )
    assert (settings.timeout, settings.get_retry_limit, settings.retry_delay_ms) == (5.0, 2, 100)
    assert type(settings.timeout) is float
    assert type(settings.get_retry_limit) is int
    with pytest.raises(ConfigurationError, match="timeout"):
        Client(API_KEY, timeout=LyingFloat(500.0), transport=transport)
    with pytest.raises(ConfigurationError, match="get_retry_limit"):
        Client(API_KEY, get_retry_limit=_LyingInt(50), transport=transport)
    assert Client(API_KEY, timeout=_LyingInt(3), transport=transport) is not None


def _fake_int() -> Any:
    class Fake:
        @property  # type: ignore[misc]
        def __class__(self) -> type:  # pyright: ignore[reportIncompatibleMethodOverride]
            return int

    return Fake()


def test_list_arguments_that_fake_their_type_are_rejected(client: Client) -> None:
    with pytest.raises(ValidationError, match="page must be at least 1"):
        client.emails.list(page=_fake_int())
    with pytest.raises(ValidationError, match="per_page must be an integer"):
        client.emails.list(per_page=_fake_int())


def test_settings_that_fake_their_type_are_rejected(transport: FakeTransport) -> None:
    with pytest.raises(ConfigurationError, match="timeout"):
        Client(API_KEY, timeout=_fake_int(), transport=transport)
    with pytest.raises(ConfigurationError, match="get_retry_limit"):
        Client(API_KEY, get_retry_limit=_fake_int(), transport=transport)


# ------------------------------------------------ duck-typed transports and SSL contexts


def _send_ok(_request: object) -> mb.HttpResponse:
    return json_response(201, SEND_OK)


class _AttrTransport:
    """Sets send and close as instance attributes, not methods."""

    def __init__(self) -> None:
        self.send = _send_ok
        self.close = lambda: None


def _transport_shapes() -> dict[str, object]:
    from types import SimpleNamespace
    from unittest import mock

    autospec = mock.create_autospec(mb.StdlibTransport, instance=True)
    autospec.send.return_value = json_response(201, SEND_OK)
    spec_mock = mock.Mock(spec=mb.StdlibTransport)
    spec_mock.send.return_value = json_response(201, SEND_OK)
    return {
        "SimpleNamespace": SimpleNamespace(send=_send_ok, close=lambda: None),
        "instance attributes": _AttrTransport(),
        "Mock(spec=StdlibTransport)": spec_mock,
        "create_autospec(StdlibTransport)": autospec,
    }


@pytest.mark.parametrize("shape", list(_transport_shapes()))
def test_duck_typed_transports_are_accepted(shape: str) -> None:
    transport: Any = _transport_shapes()[shape]
    client = Client(API_KEY, transport=transport)
    assert client.emails.send(simple_email()).email_uid == "uid-123"
    client.close()


@pytest.mark.parametrize(
    "transport",
    [object(), "transport", type("NoClose", (), {"send": _send_ok})()],
    ids=["object", "str", "no close"],
)
def test_objects_without_transport_methods_are_rejected(transport: Any) -> None:
    with pytest.raises(ConfigurationError, match="send\\(\\) and close\\(\\)"):
        Client(API_KEY, transport=transport)


def test_a_transport_with_non_callable_methods_is_rejected() -> None:
    from types import SimpleNamespace

    bad: Any = SimpleNamespace(send="x", close=None)
    with pytest.raises(ConfigurationError, match="send\\(\\) and close\\(\\)"):
        Client(API_KEY, transport=bad)


def test_a_mock_ssl_context_is_accepted() -> None:
    from unittest import mock

    context = mock.Mock(spec=ssl.SSLContext)
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    client = Client(API_KEY, ssl_context=context)
    client.close()

    unverified = mock.Mock(spec=ssl.SSLContext)
    unverified.verify_mode = ssl.CERT_NONE
    unverified.check_hostname = False
    with pytest.raises(ConfigurationError, match="must verify"):
        Client(API_KEY, ssl_context=unverified)


def test_a_registered_mapping_is_accepted_for_merge_tags() -> None:
    from collections.abc import Mapping

    class Tags:
        def __init__(self, data: dict[str, str]) -> None:
            self._data = data

        def items(self) -> Any:
            return self._data.items()

    Mapping.register(Tags)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    email = (
        mb.Email()
        .to("jane@example.com", "Jane")
        .from_("billing@example.com", "Acme")
        .subject("Hello")
        .template_id("tpl123")
        .merge_tags(Tags({"NAME": "Jane"}))  # type: ignore[arg-type]
    )
    assert email.to_request_body()["merge_tags"] == {"NAME": "Jane"}
