"""The built-in transport against a real local HTTP server. No external network is used."""

from __future__ import annotations

import http.client
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from _support import API_KEY, SEND_OK, simple_email
from mailblaze_transactional import (
    ApiError,
    Client,
    HttpRequest,
    StdlibTransport,
    TransportError,
    UnconfirmedSendError,
)

Handler = Callable[[BaseHTTPRequestHandler], None]


@dataclass
class Seen:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    peer: tuple[str, int]


@dataclass
class Server:
    url: str
    routes: list[Handler] = field(default_factory=list[Handler])
    seen: list[Seen] = field(default_factory=list[Seen])


def _json(status: int, payload: object) -> Handler:
    def handle(h: BaseHTTPRequestHandler) -> None:
        body = json.dumps(payload).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    return handle


def _start(context: ssl.SSLContext | None = None) -> tuple[ThreadingHTTPServer, Server]:
    state = Server(url="")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _any(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            state.seen.append(
                Seen(self.command, self.path, dict(self.headers.items()), body, self.client_address)
            )
            route = state.routes.pop(0) if state.routes else _json(500, {"error": "no route"})
            route(self)

        do_GET = do_POST = _any  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:
            return

    class Quiet(ThreadingHTTPServer):
        def handle_error(self, request: object, client_address: object) -> None:
            return  # failed TLS handshakes are expected in some tests

    server = Quiet(("127.0.0.1", 0), H)
    server.daemon_threads = True
    scheme = "http"
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "https"
    state.url = f"{scheme}://127.0.0.1:{server.server_address[1]}/api"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state


@pytest.fixture
def server() -> Iterator[Server]:
    httpd, state = _start()
    yield state
    httpd.shutdown()
    httpd.server_close()


def _client(server: Server, **options: object) -> Client:
    return Client(API_KEY, base_url=server.url, allow_http=True, retry_delay_ms=0, **options)  # type: ignore[arg-type]


def test_send_over_http(server: Server) -> None:
    server.routes.append(_json(201, SEND_OK))
    with _client(server) as client:
        result = client.emails.send(simple_email())
    assert result.email_uid == "uid-123"
    seen = server.seen[0]
    assert seen.method == "POST"
    assert seen.path == "/api/transactional"
    assert seen.headers["Authorization"] == API_KEY
    assert seen.headers["Content-Type"] == "application/json"
    assert seen.headers["Accept"] == "application/json"
    assert seen.headers["User-Agent"].startswith("mailblaze-transactional-python-sdk/")
    assert seen.headers.get("Accept-Encoding", "identity") == "identity"
    assert json.loads(seen.body) == simple_email().to_request_body()


def test_connections_are_reused(server: Server) -> None:
    ok: dict[str, object] = {"status": "success", "code": "050.001", "data": {"records": []}}
    server.routes.extend([_json(200, ok), _json(200, ok), _json(200, ok)])
    with _client(server) as client:
        for _ in range(3):
            client.emails.list()
    assert len({s.peer for s in server.seen}) == 1


def test_close_drops_idle_connections_and_the_client_still_works(server: Server) -> None:
    ok: dict[str, object] = {"status": "success", "code": "050.001", "data": {"records": []}}
    server.routes.extend([_json(200, ok), _json(200, ok)])
    client = _client(server)
    client.emails.list()
    client.close()
    client.emails.list()
    client.close()
    assert len({s.peer for s in server.seen}) == 2


def test_redirects_are_not_followed(server: Server) -> None:
    def redirect(h: BaseHTTPRequestHandler) -> None:
        h.send_response(302)
        h.send_header("Location", server.url + "/elsewhere")
        h.send_header("Content-Length", "0")
        h.end_headers()

    server.routes.extend([redirect, _json(200, {})])
    with _client(server) as client, pytest.raises(ApiError, match="redirect"):
        client.emails.get("abc")
    assert len(server.seen) == 1


def test_chunked_responses(server: Server) -> None:
    def chunked(h: BaseHTTPRequestHandler) -> None:
        body = json.dumps(SEND_OK).encode()
        h.send_response(201)
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()
        for part in (body[:5], body[5:]):
            h.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        h.wfile.write(b"0\r\n\r\n")

    server.routes.append(chunked)
    with _client(server) as client:
        assert client.emails.send(simple_email()).code == "000.000"


def test_a_large_content_length_is_rejected_before_reading(server: Server) -> None:
    def huge(h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Length", str(16 * 1024 * 1024 + 1))
        h.end_headers()
        h.wfile.write(b"{")

    server.routes.append(huge)
    with _client(server, get_retry_limit=0) as client, pytest.raises(TransportError) as caught:
        client.emails.list()
    assert caught.value.reason == "response"
    assert caught.value.http_status == 200


@pytest.mark.parametrize("header", ["abc", "-1", "10, 20"])
def test_a_malformed_content_length_is_rejected(server: Server, header: str) -> None:
    def bad(h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Length", header)
        h.send_header("Connection", "close")
        h.end_headers()

    server.routes.append(bad)
    with _client(server, get_retry_limit=0) as client, pytest.raises(TransportError):
        client.emails.list()


def test_a_body_over_16_mib_without_a_length_is_rejected(server: Server) -> None:
    def stream(h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)
        h.send_header("Connection", "close")
        h.end_headers()
        chunk = b" " * (1024 * 1024)
        try:
            for _ in range(17):
                h.wfile.write(chunk)
        except OSError:
            pass
        h.close_connection = True

    server.routes.append(stream)
    with _client(server) as client, pytest.raises(UnconfirmedSendError):
        client.emails.send(simple_email())


def test_a_truncated_body_on_send_is_unconfirmed(server: Server) -> None:
    def truncated(h: BaseHTTPRequestHandler) -> None:
        h.send_response(201)
        h.send_header("Content-Length", "100")
        h.end_headers()
        h.wfile.write(b'{"status":')
        h.close_connection = True

    server.routes.append(truncated)
    with _client(server) as client, pytest.raises(UnconfirmedSendError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 201
    assert len(server.seen) == 1


def test_a_truncated_body_on_get_is_retried(server: Server) -> None:
    def truncated(h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Length", "100")
        h.end_headers()
        h.wfile.write(b'{"status":')
        h.close_connection = True

    ok: dict[str, object] = {"status": "success", "code": "050.001", "data": {"records": []}}
    server.routes.extend([truncated, _json(200, ok)])
    with _client(server) as client:
        assert client.emails.list().code == "050.001"
    assert len(server.seen) == 2


def test_a_slow_response_times_out(server: Server) -> None:
    def slow(h: BaseHTTPRequestHandler) -> None:
        time.sleep(1.0)
        _json(201, SEND_OK)(h)

    server.routes.append(slow)
    with _client(server, timeout=0.2) as client, pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.reason == "timeout"
    assert caught.value.http_status is None
    assert not isinstance(caught.value, UnconfirmedSendError)


def test_a_stalled_body_after_a_2xx_send_is_unconfirmed(server: Server) -> None:
    def stall(h: BaseHTTPRequestHandler) -> None:
        h.send_response(201)
        h.send_header("Content-Length", "100")
        h.end_headers()
        h.wfile.write(b"{")
        h.wfile.flush()
        time.sleep(1.0)

    server.routes.append(stall)
    with _client(server, timeout=0.3) as client, pytest.raises(UnconfirmedSendError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 201


def test_the_timeout_covers_the_whole_body(server: Server) -> None:
    def trickle(h: BaseHTTPRequestHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Length", "200")
        h.end_headers()
        try:
            for _ in range(20):
                h.wfile.write(b" " * 10)
                h.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    server.routes.append(trickle)
    started = time.monotonic()
    with _client(server, timeout=0.5, get_retry_limit=0) as client, pytest.raises(TransportError):
        client.emails.list()
    assert time.monotonic() - started < 1.5


def test_connection_refused() -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    client = Client(
        API_KEY, base_url=f"http://127.0.0.1:{port}", allow_http=True, get_retry_limit=0
    )
    with pytest.raises(TransportError) as caught:
        client.emails.list()
    assert caught.value.reason == "connect"


def test_dns_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    client = Client(API_KEY, base_url="https://api.example.com", get_retry_limit=0)
    with pytest.raises(TransportError) as caught:
        client.emails.list()
    assert caught.value.reason == "dns"
    assert API_KEY not in repr(caught.value.__cause__)


def test_the_transport_can_be_used_directly(server: Server) -> None:
    server.routes.append(_json(200, {"ok": True}))
    transport = StdlibTransport()
    response = transport.send(HttpRequest("GET", server.url + "/x?a=1", {"Accept": "*/*"}, None, 5))
    assert response.status == 200
    assert response.headers["content-type"] == "application/json"
    assert json.loads(response.body) == {"ok": True}
    assert server.seen[0].path == "/api/x?a=1"
    assert repr(transport) == "StdlibTransport()"
    transport.close()


# --------------------------------------------------------------------------- TLS


@pytest.fixture(scope="module")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, Path]:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is not installed")
    d = tmp_path_factory.mktemp("tls")
    ca_key, ca, key, csr, cert = (
        d / n for n in ("ca.key", "ca.pem", "srv.key", "srv.csr", "srv.pem")
    )
    ext = d / "ext.cnf"
    ext.write_text(
        "subjectAltName=IP:127.0.0.1,DNS:localhost\n"
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        "authorityKeyIdentifier=keyid,issuer\n"
        "subjectKeyIdentifier=hash\n"
    )

    def run(*args: str) -> None:
        subprocess.run([openssl, *args], check=True, capture_output=True)

    run(
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(ca_key),
        "-out",
        str(ca),
        "-days",
        "2",
        "-subj",
        "/CN=Test CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
    )
    run(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(key),
        "-out",
        str(csr),
        "-subj",
        "/CN=127.0.0.1",
    )
    run(
        "x509",
        "-req",
        "-in",
        str(csr),
        "-CA",
        str(ca),
        "-CAkey",
        str(ca_key),
        "-CAcreateserial",
        "-out",
        str(cert),
        "-days",
        "2",
        "-extfile",
        str(ext),
    )
    return ca, cert, key


@pytest.fixture
def tls_server(certificates: tuple[Path, Path, Path]) -> Iterator[Server]:
    _, cert, key = certificates
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    httpd, state = _start(context)
    yield state
    httpd.shutdown()
    httpd.server_close()


def test_untrusted_certificates_are_rejected(tls_server: Server) -> None:
    tls_server.routes.append(_json(201, SEND_OK))
    client = Client(API_KEY, base_url=tls_server.url)
    with pytest.raises(TransportError) as caught:
        client.emails.send(simple_email())
    assert caught.value.reason == "tls"


def test_a_custom_ca_can_be_trusted(
    tls_server: Server, certificates: tuple[Path, Path, Path]
) -> None:
    ca, _, _ = certificates
    context = ssl.create_default_context(cafile=str(ca))
    tls_server.routes.append(_json(201, SEND_OK))
    with Client(API_KEY, base_url=tls_server.url, ssl_context=context) as client:
        assert client.emails.send(simple_email()).email_uid == "uid-123"


def test_idle_connections_expire(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mailblaze_transactional.transport._IDLE_SECONDS", 0.0)
    ok: dict[str, object] = {"status": "success", "code": "050.001", "data": {"records": []}}
    server.routes.extend([_json(200, ok), _json(200, ok)])
    with _client(server) as client:
        client.emails.list()
        client.emails.list()
    assert len({s.peer for s in server.seen}) == 2


def test_a_pooled_connection_closed_by_the_server_is_not_reused(server: Server) -> None:
    # The server answers without "Connection: close" and then closes the socket anyway.
    def then_close(h: BaseHTTPRequestHandler) -> None:
        _json(200, {"status": "success", "code": "000.000", "data": {"records": []}})(h)
        h.close_connection = True

    server.routes.extend([then_close, _json(201, SEND_OK)])
    with _client(server, get_retry_limit=0) as client:
        client.emails.list()
        time.sleep(0.2)  # let the FIN arrive
        # A send is never retried, so this only succeeds on a fresh connection.
        assert client.emails.send(simple_email()).email_uid == "uid-123"
    assert len(server.seen) == 2
    assert server.seen[0].peer != server.seen[1].peer


def test_dropped_connections_are_detected() -> None:
    from mailblaze_transactional.transport import _dropped  # pyright: ignore[reportPrivateUsage]

    fresh = http.client.HTTPConnection("127.0.0.1", 1)
    assert fresh.sock is None
    assert _dropped(fresh)

    left, right = socket.socketpair()
    with left, right:
        conn = http.client.HTTPConnection("127.0.0.1", 1)
        conn.sock = left
        assert not _dropped(conn)
        right.sendall(b"stray")
        time.sleep(0.05)
        assert _dropped(conn)

    closed = http.client.HTTPConnection("127.0.0.1", 1)
    sock = socket.socket()
    sock.close()
    closed.sock = sock
    assert _dropped(closed)  # select() rejects a closed socket


def test_a_body_shorter_than_its_content_length_is_truncated(server: Server) -> None:
    # The body is complete, valid JSON, but shorter than Content-Length.
    def short(h: BaseHTTPRequestHandler) -> None:
        body = json.dumps(SEND_OK).encode()
        h.send_response(201)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body) + 5))
        h.end_headers()
        h.wfile.write(body)
        h.close_connection = True

    server.routes.append(short)
    with _client(server) as client, pytest.raises(UnconfirmedSendError) as caught:
        client.emails.send(simple_email())
    assert caught.value.http_status == 201


def test_a_short_body_on_get_is_retried(server: Server) -> None:
    ok: dict[str, object] = {"status": "success", "code": "000.000", "data": {"records": []}}

    def short(h: BaseHTTPRequestHandler) -> None:
        body = json.dumps(ok).encode()
        h.send_response(200)
        h.send_header("Content-Length", str(len(body) + 1))
        h.end_headers()
        h.wfile.write(body)
        h.close_connection = True

    server.routes.extend([short, _json(200, ok)])
    with _client(server) as client:
        assert client.emails.list().records == ()
    assert len(server.seen) == 2


def test_a_matching_repeated_content_length_is_accepted(server: Server) -> None:
    def repeated(h: BaseHTTPRequestHandler) -> None:
        body = json.dumps(SEND_OK).encode()
        h.send_response(201)
        h.send_header("Content-Length", f"{len(body)}, {len(body)}")
        h.end_headers()
        h.wfile.write(body)
        h.close_connection = True

    server.routes.append(repeated)
    with _client(server) as client:
        assert client.emails.send(simple_email()).email_uid == "uid-123"


def test_a_204_with_a_content_length_has_no_body(server: Server) -> None:
    def no_content(h: BaseHTTPRequestHandler) -> None:
        h.send_response(204)
        h.send_header("Content-Length", "10")
        h.end_headers()

    server.routes.append(no_content)
    transport = StdlibTransport()
    try:
        response = transport.send(HttpRequest("GET", server.url + "/x", {}, None, 5))
    finally:
        transport.close()
    assert response.status == 204
    assert response.body == b""


def test_the_authorization_header_comes_from_the_api_key(server: Server) -> None:
    from mailblaze_transactional._redact import Secret

    server.routes.append(_json(200, {"ok": True}))
    transport = StdlibTransport()
    request = HttpRequest("GET", server.url + "/x", {"Accept": "*/*"}, api_key=Secret(API_KEY))
    try:
        transport.send(request)
    finally:
        transport.close()
    assert server.seen[0].headers["Authorization"] == API_KEY
    assert "Authorization" not in request.headers
    assert API_KEY not in repr(request)


def test_dropped_connections_are_detected_on_high_descriptors() -> None:
    import os
    import select

    resource = pytest.importorskip("resource")
    from mailblaze_transactional.transport import _dropped  # pyright: ignore[reportPrivateUsage]

    high = 1500
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard <= high:
        pytest.skip("the descriptor limit is too low")
    if soft != resource.RLIM_INFINITY and soft <= high:
        resource.setrlimit(resource.RLIMIT_NOFILE, (high + 10, hard))
    left, right = socket.socketpair()
    try:
        os.dup2(left.fileno(), high)
        sock = socket.socket(fileno=high)
        with sock, left, right:
            with pytest.raises(ValueError, match="filedescriptor out of range"):
                select.select([sock], [], [], 0)
            conn = http.client.HTTPConnection("127.0.0.1", 1)
            conn.sock = sock
            assert not _dropped(conn)
            right.sendall(b"stray")
            time.sleep(0.05)
            assert _dropped(conn)
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def test_dropped_connections_without_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    import select

    from mailblaze_transactional.transport import _dropped  # pyright: ignore[reportPrivateUsage]

    monkeypatch.delattr(select, "poll")
    left, right = socket.socketpair()
    with left, right:
        conn = http.client.HTTPConnection("127.0.0.1", 1)
        conn.sock = left
        assert not _dropped(conn)
        right.close()
        time.sleep(0.05)
        assert _dropped(conn)
    closed = http.client.HTTPConnection("127.0.0.1", 1)
    sock = socket.socket()
    sock.close()
    closed.sock = sock
    assert _dropped(closed)
