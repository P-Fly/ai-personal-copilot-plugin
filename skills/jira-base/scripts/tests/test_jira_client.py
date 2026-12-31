"""Tests for Jira request bodies, pagination, and retry behavior."""

from __future__ import annotations

import errno
import http.client
import io
import json
import socketserver
import ssl
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from errors import TransportError  # noqa: E402
from models import RuntimeConfig  # noqa: E402
from services.http_transport import HttpTransport  # noqa: E402
from services.jira_client import JiraClient  # noqa: E402


class FakeResponse:
    """Provide the urllib response surface used by HttpTransport."""

    def __init__(self, payload: dict[str, object] | bytes) -> None:
        raw_payload = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )
        self._stream = io.BytesIO(raw_payload)
        self.headers: dict[str, str] = {}

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, amount: int = -1) -> bytes:
        return self._stream.read(amount)

    def close(self) -> None:
        self._stream.close()


class TimedResponse(FakeResponse):
    """Advance a fake monotonic clock whenever response bytes are read."""

    def __init__(self, payload: bytes, elapsed: list[float]) -> None:
        super().__init__(payload)
        self._elapsed = elapsed

    def read(self, amount: int = -1) -> bytes:
        self._elapsed[0] += 6
        return super().read(amount)


def runtime_config(
    *,
    max_retries: int = 0,
    base_url: str = "https://jira.example.test",
    pat: str = "secret",
    retry_backoff_seconds: float = 0,
    request_timeout_seconds: float = 5,
) -> RuntimeConfig:
    """Return deterministic transport config for tests."""

    return RuntimeConfig(
        base_url=base_url,
        pat=pat,
        request_timeout_seconds=request_timeout_seconds,
        output_root=Path("/tmp/out"),
        default_search_limit=50,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        max_attachment_bytes=100,
        max_total_attachment_bytes=1000,
    )


class JiraClientTests(unittest.TestCase):
    """Verify complete paging and transport failure classification."""

    def test_get_issue_requests_all_fields_and_field_names(self) -> None:
        """Request field names while preserving custom field IDs and values."""

        payload = {
            "id": "10001",
            "key": "ABC-1",
            "fields": {"customfield_10000": ["User(user)"]},
            "names": {"customfield_10000": "Participants"},
        }
        opener = Mock(return_value=FakeResponse(payload))
        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        self.assertEqual(client.get_issue("ABC-1"), payload)

        opener.assert_called_once()
        request = opener.call_args.args[0]
        url = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(request.method, "GET")
        self.assertEqual(url.path, "/rest/api/2/issue/ABC-1")
        self.assertEqual(
            urllib.parse.parse_qs(url.query),
            {"fields": ["*all"], "expand": ["names"]},
        )

    def test_redirect_chain_shares_attempt_deadline(self) -> None:
        """Every redirected open must receive only the remaining budget."""

        elapsed = [0.0]
        timeouts: list[float] = []

        class Redirects(urllib.request.BaseHandler):
            handler_order = 100

            def http_open(self, request: urllib.request.Request) -> object:
                timeouts.append(request.timeout)
                elapsed[0] += 0.6
                headers = Message()
                headers["Location"] = "/next"
                response = urllib.response.addinfourl(
                    io.BytesIO(b""), headers, request.full_url, 302
                )
                response.msg = "Found"
                return response

        build_opener = urllib.request.build_opener
        with patch(
            "services.http_transport.urllib.request.build_opener",
            side_effect=lambda *handlers: build_opener(*handlers, Redirects()),
        ):
            transport = HttpTransport(
                runtime_config(base_url="http://localhost", request_timeout_seconds=1),
                clock=lambda: elapsed[0],
            )

        with self.assertRaisesRegex(TransportError, "total timeout"):
            transport.request_json("GET", "/start")

        self.assertEqual(len(timeouts), 2)
        self.assertAlmostEqual(timeouts[0], 1.0)
        self.assertAlmostEqual(timeouts[1], 0.4)

    def test_default_opener_bounds_status_and_header_drip(self) -> None:
        """An unfinished status or header line cannot defeat the total deadline."""

        for prefix in (b"HTTP/1.1 200 ", b"HTTP/1.1 200 OK\r\nX-Slow: "):
            with self.subTest(prefix=prefix):
                stop = threading.Event()

                class DripHandler(BaseHTTPRequestHandler):
                    def do_GET(self) -> None:
                        try:
                            self.connection.sendall(prefix)
                            while not stop.wait(0.02):
                                self.connection.sendall(b"x")
                        except OSError:
                            pass

                    def log_message(self, format: str, *args: object) -> None:
                        return None

                server = ThreadingHTTPServer(("127.0.0.1", 0), DripHandler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    transport = HttpTransport(
                        runtime_config(
                            base_url=f"http://127.0.0.1:{server.server_port}",
                            request_timeout_seconds=0.15,
                        )
                    )
                    started = time.monotonic()
                    with self.assertRaisesRegex(TransportError, "total timeout"):
                        transport.request_json("GET", "/drip")
                    self.assertLess(time.monotonic() - started, 0.8)
                finally:
                    stop.set()
                    server.shutdown()
                    server.server_close()
                    thread.join()

    def test_name_resolution_wait_is_bounded(self) -> None:
        """A blocked resolver must never continue into an authenticated request."""

        release = threading.Event()
        completed = threading.Event()

        def resolve(*args: object) -> list[object]:
            release.wait()
            completed.set()
            return []

        transport = HttpTransport(
            runtime_config(base_url="http://localhost", request_timeout_seconds=0.1)
        )
        try:
            with patch("services.http_transport.socket.getaddrinfo", side_effect=resolve):
                started = time.monotonic()
                with self.assertRaisesRegex(TransportError, "total timeout"):
                    transport.request_json("GET", "/request")
                self.assertLess(time.monotonic() - started, 0.8)
        finally:
            release.set()
            self.assertTrue(completed.wait(1))

    def test_tls_handshake_and_proxy_connect_share_deadline(self) -> None:
        """TLS and dripped proxy tunnel headers must obey the attempt budget."""

        for use_proxy in (False, True):
            with self.subTest(use_proxy=use_proxy):
                stop = threading.Event()
                received = threading.Event()

                class StalledHandler(socketserver.StreamRequestHandler):
                    def handle(self) -> None:
                        try:
                            if use_proxy:
                                self.rfile.readline()
                                while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                                    pass
                                self.request.sendall(b"HTTP/1.0 200 OK\r\nX-Slow: ")
                                received.set()
                                while not stop.wait(0.02):
                                    self.request.sendall(b"x")
                            else:
                                self.request.recv(4096)
                                received.set()
                                stop.wait(2)
                        except OSError:
                            pass

                server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), StalledHandler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                proxy_url = f"http://127.0.0.1:{server.server_address[1]}"
                proxies = urllib.request.ProxyHandler({"https": proxy_url} if use_proxy else {})
                base_url = (
                    "https://jira.example.test" if use_proxy
                    else f"https://127.0.0.1:{server.server_address[1]}"
                )
                build_opener = urllib.request.build_opener

                def configured_opener(*handlers: object) -> object:
                    return build_opener(*(
                        proxies if isinstance(handler, urllib.request.ProxyHandler) else handler
                        for handler in handlers
                    ))

                try:
                    with (
                        patch("services.http_transport.urllib.request.build_opener", side_effect=configured_opener),
                        patch("urllib.request.proxy_bypass", return_value=False),
                    ):
                        transport = HttpTransport(
                            runtime_config(base_url=base_url, request_timeout_seconds=0.15)
                        )
                        started = time.monotonic()
                        with self.assertRaisesRegex(TransportError, "total timeout"):
                            transport.request_json("GET", "/request")
                        self.assertTrue(received.is_set())
                        self.assertLess(time.monotonic() - started, 0.8)
                finally:
                    stop.set()
                    server.shutdown()
                    server.server_close()
                    thread.join()

    def test_rejects_invalid_present_pagination_offsets(self) -> None:
        """An optional offset must be a matching integer when provided."""

        for offset in (None, False, "0", -1, 1):
            for operation in ("search", "history", "comments"):
                with self.subTest(offset=offset, operation=operation):
                    payload = {
                        "startAt": offset,
                        "total": 1,
                        "issues": [{"key": "ABC-1"}],
                        "values": [{"id": "1"}],
                        "comments": [{"id": "1"}],
                    }
                    opener = Mock(return_value=FakeResponse(payload))
                    client = JiraClient(HttpTransport(runtime_config(), opener=opener))
                    if operation == "search":
                        result = client.search_all("key = ABC-1", 50)
                        self.assertFalse(result.consistent)
                        self.assertTrue(
                            any("offset" in failure.message for failure in result.failures)
                        )
                    else:
                        with self.assertRaisesRegex(TransportError, "offset"):
                            if operation == "history":
                                client.get_histories("ABC-1", 50)
                            else:
                                client.get_comments("ABC-1", 50)
                    self.assertEqual(opener.call_count, 1)

    def test_search_posts_jql_body_and_fetches_all_pages(self) -> None:
        """Fifty matches at page size ten should make exactly five POSTs."""

        requests = []

        def opener(request: object, **_: object) -> FakeResponse:
            requests.append(request)
            body = json.loads(request.data.decode("utf-8"))
            start_at = body["startAt"]
            issues = [
                {"id": str(index), "key": f"ABC-{index}"}
                for index in range(start_at + 1, start_at + 11)
            ]
            return FakeResponse({"total": 50, "issues": issues})

        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )
        snapshot = client.search_all("project = ABC ORDER BY key", 10)

        self.assertEqual(len(snapshot.issues), 50)
        self.assertTrue(snapshot.consistent)
        self.assertEqual(len(requests), 5)
        for request in requests:
            self.assertEqual(request.method, "POST")
            self.assertNotIn("jql=", request.full_url)
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(body["jql"], "project = ABC ORDER BY key")
            self.assertEqual(body["maxResults"], 10)

    def test_search_continues_when_server_reduces_page_size(self) -> None:
        """A server page cap must not truncate a larger requested page."""

        requests = []

        def opener(request: object, **_: object) -> FakeResponse:
            requests.append(request)
            body = json.loads(request.data.decode("utf-8"))
            start_at = body["startAt"]
            remaining = 5 - start_at
            count = min(2, remaining)
            issues = [
                {"id": str(index), "key": f"ABC-{index}"}
                for index in range(start_at + 1, start_at + count + 1)
            ]
            return FakeResponse({"total": 5, "issues": issues})

        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        snapshot = client.search_all("project = ABC", 10)

        self.assertTrue(snapshot.consistent)
        self.assertEqual(len(snapshot.issues), 5)
        self.assertEqual(len(requests), 3)

    def test_invalid_search_total_stops_after_current_page(self) -> None:
        """A non-empty page without a usable total must not loop indefinitely."""

        opener = Mock(
            return_value=FakeResponse(
                {"issues": [{"id": "1", "key": "ABC-1"}]}
            )
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 1)

        self.assertFalse(snapshot.consistent)
        self.assertEqual([issue["key"] for issue in snapshot.issues], ["ABC-1"])
        self.assertEqual(opener.call_count, 1)
        self.assertTrue(
            any("valid total" in failure.message for failure in snapshot.failures)
        )

    def test_mismatched_search_start_offset_stops_paging(self) -> None:
        """A response offset must match the requested search page."""

        opener = Mock(
            return_value=FakeResponse(
                {
                    "startAt": 123456,
                    "total": 2,
                    "issues": [{"id": "1", "key": "ABC-1"}],
                }
            )
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 1)

        self.assertFalse(snapshot.consistent)
        self.assertEqual(opener.call_count, 1)
        self.assertTrue(
            any("requested offset" in failure.message for failure in snapshot.failures)
        )
        self.assertTrue(all("123456" not in failure.message for failure in snapshot.failures))

    def test_retries_429_using_retry_after(self) -> None:
        """A transient 429 should retry and then return the response."""

        response = FakeResponse({"total": 0, "issues": []})
        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            429,
            "Too Many Requests",
            {"Retry-After": "0"},
            io.BytesIO(b"busy"),
        )
        opener = Mock(side_effect=[http_error, response])
        sleeper = Mock()
        client = JiraClient(
            HttpTransport(
                runtime_config(max_retries=1),
                opener=opener,
                sleeper=sleeper,
            ),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 10)

        self.assertTrue(snapshot.consistent)
        self.assertEqual(opener.call_count, 2)
        sleeper.assert_called_once_with(0.0)
        self.assertTrue(http_error.closed)

    def test_non_finite_retry_after_uses_configured_backoff(self) -> None:
        """A non-finite server delay must never reach the sleeper."""

        response = FakeResponse({"total": 0, "issues": []})
        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            429,
            "Too Many Requests",
            {"Retry-After": "NaN"},
            io.BytesIO(b"busy"),
        )
        opener = Mock(side_effect=[http_error, response])
        sleeper = Mock()
        client = JiraClient(
            HttpTransport(
                runtime_config(max_retries=1, retry_backoff_seconds=2),
                opener=opener,
                sleeper=sleeper,
            )
        )

        client.search_all("project = ABC", 10)

        sleeper.assert_called_once_with(2)

    def test_rejects_relative_attachment_url_without_root_slash(self) -> None:
        """Malformed relative attachment URLs must become transport failures."""

        transport = HttpTransport(runtime_config(), opener=Mock())
        with self.assertRaisesRegex(TransportError, "must start with '/'"):
            transport.consume_stream(
                "attachments/1",
                lambda stream, headers: None,
            )

    def test_does_not_retry_permanent_client_error(self) -> None:
        """Invalid JQL and other permanent 4xx responses must not retry."""

        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            400,
            "Bad Request",
            {},
            io.BytesIO(b"invalid JQL"),
        )
        opener = Mock(side_effect=http_error)
        transport = HttpTransport(
            runtime_config(max_retries=3),
            opener=opener,
            sleeper=Mock(),
        )

        with self.assertRaises(TransportError) as error:
            transport.request_json(
                "POST",
                "/rest/api/2/search",
                body={"jql": "bad"},
            )

        self.assertEqual(error.exception.http_status, 400)
        self.assertEqual(opener.call_count, 1)
        self.assertTrue(http_error.closed)

    def test_http_error_body_redacts_pat(self) -> None:
        """A server-reflected bearer value must not enter public failures."""

        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            400,
            "secret " + "reason" * 1000,
            {},
            io.BytesIO(b"rejected token secret"),
        )
        transport = HttpTransport(runtime_config(), opener=Mock(side_effect=http_error))

        with self.assertRaises(TransportError) as error:
            transport.request_json("GET", "/rest/api/2/myself")

        self.assertNotIn("secret", str(error.exception))
        self.assertNotIn("reason", str(error.exception))
        self.assertNotIn("rejected token", str(error.exception))
        self.assertLessEqual(len(str(error.exception)), 4200)

    def test_http_error_body_does_not_leak_long_pat_prefix(self) -> None:
        """A reflected long PAT must not survive a bounded body read."""

        pat = "x" * 5000
        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            400,
            "Bad Request",
            {},
            io.BytesIO(pat.encode("utf-8")),
        )
        transport = HttpTransport(
            runtime_config(pat=pat),
            opener=Mock(side_effect=http_error),
        )

        with self.assertRaises(TransportError) as error:
            transport.request_json("GET", "/rest/api/2/myself")

        self.assertNotIn("x" * 100, str(error.exception))

    def test_http_status_matching_pat_is_redacted(self) -> None:
        """The complete HTTP diagnostic must pass through PAT redaction."""

        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            503,
            "Unavailable",
            {},
            io.BytesIO(b"busy"),
        )
        transport = HttpTransport(
            runtime_config(pat="503"),
            opener=Mock(side_effect=http_error),
        )

        with self.assertRaises(TransportError) as error:
            transport.request_json("GET", "/rest/api/2/myself")

        self.assertNotIn("503", str(error.exception))

    def test_static_transport_text_matching_pat_is_redacted(self) -> None:
        """Static prefixes and replacement markers must not reproduce the PAT."""

        for pat in ("Jira", "REDACTED", "x" * 5000):
            with self.subTest(pat=pat):
                transport = HttpTransport(
                    runtime_config(pat=pat),
                    opener=Mock(side_effect=urllib.error.URLError(pat)),
                )

                with self.assertRaises(TransportError) as error:
                    transport.request_json("GET", "/rest/api/2/myself")

                self.assertNotIn(pat, str(error.exception))
                if len(pat) > 4096:
                    self.assertNotIn("x" * 100, str(error.exception))

    def test_http_error_body_uses_attempt_deadline(self) -> None:
        """A slow error body must not extend a completed request attempt."""

        elapsed = [0.0]
        http_error = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/search",
            400,
            "Bad Request",
            {},
            TimedResponse(b"delayed secret", elapsed),
        )
        transport = HttpTransport(
            runtime_config(),
            opener=Mock(side_effect=http_error),
            clock=lambda: elapsed[0],
        )

        with self.assertRaises(TransportError) as error:
            transport.request_json("GET", "/rest/api/2/myself")

        self.assertNotIn("delayed", str(error.exception))
        self.assertNotIn("secret", str(error.exception))

    def test_non_status_transport_errors_are_redacted_and_bounded(self) -> None:
        """Proxy and malformed-status errors must not expose untrusted text."""

        failures = (
            urllib.error.URLError("secret\n" + "proxy" * 2000),
            http.client.BadStatusLine("secret\n" + "status" * 2000),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                transport = HttpTransport(
                    runtime_config(),
                    opener=Mock(side_effect=failure),
                )

                with self.assertRaises(TransportError) as error:
                    transport.request_json("GET", "/rest/api/2/myself")

                message = str(error.exception)
                self.assertNotIn("secret", message)
                self.assertNotIn("\n", message)
                self.assertLessEqual(len(message), 4200)

    def test_dynamic_request_path_is_not_exposed_by_transport_failure(self) -> None:
        """A Jira-derived identifier must not enter a public transport error."""

        client = JiraClient(
            HttpTransport(
                runtime_config(),
                opener=Mock(side_effect=urllib.error.URLError("network down")),
            )
        )

        with self.assertRaises(TransportError) as error:
            client.get_issue("secret")

        self.assertNotIn("secret", str(error.exception))

    def test_rejects_oversized_or_non_standard_json(self) -> None:
        """Jira responses must be bounded standards-compliant JSON objects."""

        responses = (
            FakeResponse(b'{"value":"' + b"x" * (16 * 1024 * 1024) + b'"}'),
            FakeResponse(b'{"value":NaN}'),
            FakeResponse(b'{"value":1e400}'),
            FakeResponse(b'{"value":1,"value":2}'),
        )
        for response in responses:
            with self.subTest(response=response):
                transport = HttpTransport(runtime_config(), opener=Mock(return_value=response))
                with self.assertRaises(TransportError) as error:
                    transport.request_json("GET", "/rest/api/2/myself")
                self.assertFalse(error.exception.retryable)

    def test_malformed_success_response_is_redacted_and_bounded(self) -> None:
        """Strict JSON errors must not echo sensitive or oversized input values."""

        for key in ("secret", "x" * 200_000):
            with self.subTest(key_length=len(key)):
                payload = f'{{"{key}":1,"{key}":2}}'.encode("utf-8")
                transport = HttpTransport(
                    runtime_config(),
                    opener=Mock(return_value=FakeResponse(payload)),
                )

                with self.assertRaises(TransportError) as error:
                    transport.request_json("GET", "/rest/api/2/myself")

                message = str(error.exception)
                self.assertNotIn("secret", message)
                self.assertLessEqual(len(message), 4200)

    def test_real_drip_response_obeys_total_deadline(self) -> None:
        """Periodic bytes must not keep a Jira response alive past its deadline."""

        class DripHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                payload = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    for byte in payload:
                        self.wfile.write(bytes((byte,)))
                        self.wfile.flush()
                        time.sleep(0.1)
                except OSError:
                    pass

            def log_message(self, format: str, *args: object) -> None:
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), DripHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started_at = time.monotonic()
        elapsed = float("inf")
        try:
            transport = HttpTransport(
                runtime_config(
                    base_url=f"http://127.0.0.1:{server.server_port}",
                    request_timeout_seconds=0.25,
                )
            )
            with self.assertRaisesRegex(TransportError, "total timeout"):
                transport.request_json("GET", "/drip")
            elapsed = time.monotonic() - started_at
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

        self.assertLess(elapsed, 1.0)

    def test_total_deadline_covers_json_and_attachment_reads(self) -> None:
        """Slow response streams must not extend one attempt indefinitely."""

        for is_attachment in (False, True):
            with self.subTest(is_attachment=is_attachment):
                elapsed = [0.0]
                response = TimedResponse(b"{}", elapsed)
                transport = HttpTransport(
                    runtime_config(),
                    opener=Mock(return_value=response),
                    clock=lambda: elapsed[0],
                )

                with self.assertRaises(TransportError) as error:
                    if is_attachment:
                        transport.consume_stream(
                            "/attachment/1",
                            lambda stream, headers: stream.read(),
                        )
                    else:
                        transport.request_json("GET", "/rest/api/2/myself")

                self.assertTrue(error.exception.retryable)
                self.assertIn("total timeout", str(error.exception))

    def test_invalid_limit_jql_is_submitted_unchanged_and_not_retried(self) -> None:
        """The client should not reinterpret a LIMIT token in complete JQL."""

        submitted_jql = "project = ABC LIMIT 1"

        def opener(request: object, **_: object) -> FakeResponse:
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(body["jql"], submitted_jql)
            raise urllib.error.HTTPError(
                request.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(b"LIMIT is not valid JQL"),
            )

        opener_mock = Mock(side_effect=opener)
        client = JiraClient(
            HttpTransport(
                runtime_config(max_retries=3),
                opener=opener_mock,
                sleeper=Mock(),
            ),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all(submitted_jql, 10)

        self.assertFalse(snapshot.consistent)
        self.assertEqual(opener_mock.call_count, 1)
        self.assertTrue(
            any("HTTP 400" in failure.message for failure in snapshot.failures)
        )

    def test_duplicate_issue_key_marks_selection_inconsistent(self) -> None:
        """Cross-page duplicate keys must produce a selection failure."""

        responses = [
            FakeResponse(
                {
                    "total": 3,
                    "issues": [
                        {"id": "1", "key": "ABC-1"},
                        {"id": "2", "key": "ABC-2"},
                    ],
                }
            ),
            FakeResponse(
                {
                    "total": 3,
                    "issues": [
                        {"id": "2", "key": "ABC-2"},
                    ],
                }
            ),
        ]
        opener = Mock(side_effect=responses)
        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 2)

        self.assertFalse(snapshot.consistent)
        self.assertEqual(len(snapshot.issues), 2)
        self.assertTrue(
            any("duplicate issue key" in failure.message for failure in snapshot.failures)
        )

    def test_histories_and_comments_paginate_independently(self) -> None:
        """Each issue subresource should exhaust its own pagination sequence."""

        history_responses = [
            FakeResponse({"total": 5, "values": [{"id": "1"}, {"id": "2"}]}),
            FakeResponse({"total": 5, "values": [{"id": "3"}, {"id": "4"}]}),
            FakeResponse({"total": 5, "values": [{"id": "5"}]}),
        ]
        comment_responses = [
            FakeResponse({"total": 3, "comments": [{"id": "a"}, {"id": "b"}]}),
            FakeResponse({"total": 3, "comments": [{"id": "c"}]}),
        ]
        requests = []

        def opener(request: object, **_: object) -> FakeResponse:
            requests.append(request)
            if request.full_url.split("?", 1)[0].endswith("/changelog"):
                return history_responses.pop(0)
            return comment_responses.pop(0)

        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        histories = client.get_histories("ABC-1", 2)
        comments = client.get_comments("ABC-1", 2)

        self.assertEqual(
            [item["id"] for item in histories.records],
            ["1", "2", "3", "4", "5"],
        )
        self.assertEqual([item["id"] for item in comments], ["a", "b", "c"])
        starts = [
            urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)[
                "startAt"
            ][0]
            for request in requests
        ]
        self.assertEqual(starts, ["0", "2", "4", "0", "2"])

    def test_histories_fall_back_to_complete_expanded_changelog(self) -> None:
        """Jira Server may expose changelog only through issue expansion."""

        missing_endpoint = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/issue/ABC-1/changelog",
            404,
            "Not Found",
            {},
            io.BytesIO(b"missing"),
        )
        expanded = FakeResponse(
            {
                "id": "1",
                "changelog": {
                    "startAt": 0,
                    "maxResults": 2,
                    "total": 2,
                    "histories": [{"id": "1"}, {"id": "2"}],
                },
            }
        )
        opener = Mock(side_effect=[missing_endpoint, expanded])
        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        histories = client.get_histories("ABC-1", 50)

        self.assertEqual([history["id"] for history in histories.records], ["1", "2"])
        self.assertEqual(
            histories.source_api,
            "/rest/api/2/issue/ABC-1?fields=id&expand=changelog",
        )
        self.assertIn("expand=changelog", opener.call_args_list[1].args[0].full_url)

    def test_rejects_truncated_expanded_changelog(self) -> None:
        """The compatibility fallback must not hide omitted history records."""

        missing_endpoint = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/issue/ABC-1/changelog",
            404,
            "Not Found",
            {},
            io.BytesIO(b"missing"),
        )
        expanded = FakeResponse(
            {
                "changelog": {
                    "startAt": 0,
                    "maxResults": 1,
                    "total": 2,
                    "histories": [{"id": "1"}],
                },
            }
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=Mock(side_effect=[missing_endpoint, expanded]))
        )

        with self.assertRaisesRegex(TransportError, "count did not match"):
            client.get_histories("ABC-1", 50)

    def test_does_not_fall_back_when_later_changelog_page_is_missing(self) -> None:
        """Only an initial endpoint 404 may use the expanded fallback."""

        later_page_missing = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/issue/ABC-1/changelog",
            404,
            "Not Found",
            {},
            io.BytesIO(b"missing"),
        )
        opener = Mock(
            side_effect=[
                FakeResponse({"total": 2, "values": [{"id": "1"}]}),
                later_page_missing,
            ]
        )
        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        with self.assertRaises(TransportError) as error:
            client.get_histories("ABC-1", 1)

        self.assertEqual(error.exception.http_status, 404)
        self.assertEqual(opener.call_count, 2)

    def test_rejects_duplicate_expanded_changelog_history_id(self) -> None:
        """Embedded fallback records must satisfy the same ID uniqueness rule."""

        missing_endpoint = urllib.error.HTTPError(
            "https://jira.example.test/rest/api/2/issue/ABC-1/changelog",
            404,
            "Not Found",
            {},
            io.BytesIO(b"missing"),
        )
        expanded = FakeResponse(
            {
                "changelog": {
                    "startAt": 0,
                    "total": 2,
                    "histories": [{"id": "1"}, {"id": "1"}],
                },
            }
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=Mock(side_effect=[missing_endpoint, expanded]))
        )

        with self.assertRaisesRegex(TransportError, "duplicate record ID"):
            client.get_histories("ABC-1", 50)

    def test_subresource_continues_when_server_reduces_page_size(self) -> None:
        """Subresource paging should advance by the actual non-empty page."""

        opener = Mock(
            side_effect=[
                FakeResponse({"total": 3, "comments": [{"id": "1"}]}),
                FakeResponse({"total": 3, "comments": [{"id": "2"}]}),
                FakeResponse({"total": 3, "comments": [{"id": "3"}]}),
            ]
        )
        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        comments = client.get_comments("ABC-1", 2)

        self.assertEqual([comment["id"] for comment in comments], ["1", "2", "3"])
        self.assertEqual(opener.call_count, 3)

    def test_rejects_repeated_short_subresource_page(self) -> None:
        """Repeated IDs must not satisfy a reported total by raw page count."""

        opener = Mock(
            side_effect=[
                FakeResponse({"total": 3, "comments": [{"id": "1"}]}),
                FakeResponse({"total": 3, "comments": [{"id": "1"}]}),
            ]
        )
        client = JiraClient(HttpTransport(runtime_config(), opener=opener))

        with self.assertRaisesRegex(TransportError, "duplicate record ID"):
            client.get_comments("ABC-1", 2)

    def test_rejects_subresource_record_without_usable_id(self) -> None:
        """Records without stable IDs cannot prove pagination completeness."""

        client = JiraClient(
            HttpTransport(
                runtime_config(),
                opener=Mock(
                    return_value=FakeResponse(
                        {"total": 1, "comments": [{"body": "missing id"}]}
                    )
                ),
            )
        )

        with self.assertRaisesRegex(TransportError, "without a usable ID"):
            client.get_comments("ABC-1", 2)

    def test_rejects_mismatched_subresource_start_offset(self) -> None:
        """A response offset must match the page that was requested."""

        client = JiraClient(
            HttpTransport(
                runtime_config(),
                opener=Mock(
                    return_value=FakeResponse(
                        {
                            "startAt": 123456,
                            "total": 1,
                            "comments": [{"id": "1"}],
                        }
                    )
                ),
            )
        )

        with self.assertRaises(TransportError) as error:
            client.get_comments("ABC-1", 2)

        self.assertIn("requested offset", str(error.exception))
        self.assertNotIn("123456", str(error.exception))

    def test_empty_subresource_page_before_total_is_an_error(self) -> None:
        """An empty page must not silently stand in for unreadable records."""

        client = JiraClient(
            HttpTransport(
                runtime_config(),
                opener=Mock(
                        return_value=FakeResponse({"total": 123456, "comments": []})
                ),
            )
        )

        with self.assertRaises(TransportError) as error:
            client.get_comments("ABC-1", 2)

        self.assertIn("ended before the reported total", str(error.exception))
        self.assertNotIn("123456", str(error.exception))

    def test_rejects_subresource_records_exceeding_reported_total(self) -> None:
        """A non-empty page must not overrun Jira's reported total."""

        cases = (
            (0, [{"id": "1"}]),
            (1, [{"id": "1"}, {"id": "2"}]),
        )
        for reported_total, comments in cases:
            with self.subTest(reported_total=reported_total):
                client = JiraClient(
                    HttpTransport(
                        runtime_config(),
                        opener=Mock(
                            return_value=FakeResponse(
                                {"total": reported_total, "comments": comments}
                            )
                        ),
                    )
                )

                with self.assertRaisesRegex(
                    TransportError,
                    "exceeded the reported total",
                ):
                    client.get_comments("ABC-1", 2)

    def test_changed_search_total_marks_selection_inconsistent(self) -> None:
        """A changing Jira total should be retained as explicit evidence."""

        opener = Mock(
            side_effect=[
                FakeResponse(
                    {
                        "total": 3,
                        "issues": [
                            {"id": "1", "key": "ABC-1"},
                            {"id": "2", "key": "ABC-2"},
                        ],
                    }
                ),
                FakeResponse(
                    {
                        "total": 123456,
                        "issues": [
                            {"id": "3", "key": "ABC-3"},
                            {"id": "4", "key": "ABC-4"},
                        ],
                    }
                ),
            ]
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 2)

        self.assertFalse(snapshot.consistent)
        self.assertTrue(
            any("total changed" in failure.message for failure in snapshot.failures)
        )
        self.assertTrue(all("123456" not in failure.message for failure in snapshot.failures))

    def test_server_side_result_cap_marks_selection_inconsistent(self) -> None:
        """An empty page before the reported total should expose truncation."""

        opener = Mock(
            side_effect=[
                FakeResponse(
                    {
                        "total": 123456,
                        "issues": [
                            {"id": "1", "key": "ABC-1"},
                            {"id": "2", "key": "ABC-2"},
                        ],
                    }
                ),
                FakeResponse({"total": 123456, "issues": []}),
            ]
        )
        client = JiraClient(
            HttpTransport(runtime_config(), opener=opener),
            clock=lambda: "2026-08-27T00:00:00Z",
        )

        snapshot = client.search_all("project = ABC", 2)

        self.assertFalse(snapshot.consistent)
        self.assertEqual(len(snapshot.issues), 2)
        self.assertTrue(
            any("did not match" in failure.message for failure in snapshot.failures)
        )
        self.assertTrue(all("123456" not in failure.message for failure in snapshot.failures))

    def test_retries_5xx_until_exhausted(self) -> None:
        """Transient server errors should stop after the configured attempts."""

        errors = [
            urllib.error.HTTPError(
                "https://jira.example.test/rest/api/2/search",
                503,
                "Unavailable",
                {},
                io.BytesIO(b"busy"),
            )
            for _ in range(3)
        ]
        opener = Mock(side_effect=errors)
        sleeper = Mock()
        transport = HttpTransport(
            runtime_config(max_retries=2),
            opener=opener,
            sleeper=sleeper,
        )

        with self.assertRaises(TransportError) as error:
            transport.request_json("GET", "/rest/api/2/myself")

        self.assertEqual(error.exception.http_status, 503)
        self.assertTrue(error.exception.retryable)
        self.assertEqual(opener.call_count, 3)
        self.assertEqual(sleeper.call_count, 2)
        self.assertTrue(all(http_error.closed for http_error in errors))

    def test_does_not_retry_permanent_url_errors(self) -> None:
        """TLS and permanent local failures must fail on the first attempt."""

        reasons = (
            ssl.SSLCertVerificationError(1, "certificate verify failed"),
            OSError(errno.EINVAL, "invalid argument"),
        )
        for reason in reasons:
            with self.subTest(reason=reason):
                opener = Mock(side_effect=urllib.error.URLError(reason))
                sleeper = Mock()
                transport = HttpTransport(
                    runtime_config(max_retries=2),
                    opener=opener,
                    sleeper=sleeper,
                )

                with self.assertRaises(TransportError) as error:
                    transport.request_json("GET", "/rest/api/2/myself")

                self.assertFalse(error.exception.retryable)
                self.assertEqual(opener.call_count, 1)
                sleeper.assert_not_called()

    def test_retries_transient_tls_eof(self) -> None:
        """An interrupted TLS stream is retryable in direct and wrapped forms."""

        errors = (
            ssl.SSLEOFError(8, "unexpected EOF"),
            urllib.error.URLError(ssl.SSLEOFError(8, "unexpected EOF")),
        )
        for transient_error in errors:
            with self.subTest(error=transient_error):
                opener = Mock(
                    side_effect=[transient_error, FakeResponse({"ok": True})]
                )
                transport = HttpTransport(
                    runtime_config(max_retries=1),
                    opener=opener,
                    sleeper=Mock(),
                )

                self.assertEqual(
                    transport.request_json("GET", "/rest/api/2/myself"),
                    {"ok": True},
                )
                self.assertEqual(opener.call_count, 2)

    def test_rejects_attachment_url_from_another_origin(self) -> None:
        """Bearer credentials must never be sent to an untrusted attachment host."""

        opener = Mock()
        transport = HttpTransport(runtime_config(), opener=opener)

        with self.assertRaises(TransportError) as error:
            transport.consume_stream(
                "https://files.example.test/attachment/1?token=secret&detail="
                + "x" * 5000,
                lambda stream, headers: None,
            )

        message = str(error.exception)
        self.assertIn("configured Jira origin", message)
        self.assertNotIn("secret", message)
        self.assertLessEqual(len(message), 4200)
        opener.assert_not_called()

    def test_rejects_malformed_attachment_url(self) -> None:
        """Invalid URL ports must be reported as transport failures."""

        transport = HttpTransport(runtime_config(), opener=Mock())

        with self.assertRaisesRegex(TransportError, r"valid HTTP\(S\) origin"):
            transport.consume_stream(
                "https://jira.example.test:not-a-port/attachment/1",
                lambda stream, headers: None,
            )

    def test_loopback_default_opener_disables_environment_proxies(self) -> None:
        """A loopback PAT must never be sent to a configured HTTP proxy."""

        with patch(
            "services.http_transport.urllib.request.ProxyHandler"
        ) as proxy_handler, patch(
            "services.http_transport.urllib.request.build_opener",
            return_value=Mock(),
        ):
            HttpTransport(runtime_config(base_url="http://127.0.0.1:8080"))

        proxy_handler.assert_called_once_with({})

    def test_default_opener_blocks_cross_origin_redirect(self) -> None:
        """A Jira response must not cause a request to another origin."""

        target_visits = 0

        class TargetHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                nonlocal target_visits
                target_visits += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, format: str, *args: object) -> None:
                return None

        target_server = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(302)
                self.send_header(
                    "Location",
                    f"http://127.0.0.1:{target_server.server_port}/target",
                )
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return None

        redirect_server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        servers = (target_server, redirect_server)
        threads = [
            threading.Thread(target=server.serve_forever, daemon=True)
            for server in servers
        ]
        for thread in threads:
            thread.start()
        try:
            transport = HttpTransport(
                runtime_config(
                    base_url=f"http://127.0.0.1:{redirect_server.server_port}"
                )
            )
            with self.assertRaisesRegex(TransportError, "HTTP 302"):
                transport.request_json("GET", "/redirect")
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join()

        self.assertEqual(target_visits, 0)

    def test_default_opener_does_not_forward_token_on_same_origin_redirect(self) -> None:
        """A permitted redirect target must not receive the bearer token."""

        received_authorization: dict[str, str | None] = {}

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                received_authorization[self.path] = self.headers.get("Authorization")
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/target")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, format: str, *args: object) -> None:
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            transport = HttpTransport(
                runtime_config(base_url=f"http://127.0.0.1:{server.server_port}")
            )
            self.assertEqual(transport.request_json("GET", "/redirect"), {})
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

        self.assertEqual(received_authorization["/redirect"], "Bearer secret")
        self.assertIsNone(received_authorization["/target"])


if __name__ == "__main__":
    unittest.main()