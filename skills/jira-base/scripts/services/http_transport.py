"""Authenticated Jira HTTP transport with bounded retry behavior."""

from __future__ import annotations

import errno
import http.client
import json
import math
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from typing import Any, BinaryIO, Iterator, TypeVar

from errors import TransportError, redact_sensitive_message
from models import RuntimeConfig
from services.strict_json import strict_json_loads


MAX_RETRY_DELAY_SECONDS = 60.0
MAX_JSON_RESPONSE_BYTES = 16 * 1024 * 1024
RESPONSE_CHUNK_BYTES = 64 * 1024
MAX_HTTP_ERROR_TEXT_CHARS = 4096
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_Result = TypeVar("_Result")
_DNS_SLOTS = threading.BoundedSemaphore(4)
_ACTIVE_DEADLINE: ContextVar["_AttemptDeadline"] = ContextVar("jira_attempt_deadline")


class _AttemptDeadline:
    """Bound synchronous network activity and cancel its sockets at expiry."""

    def __init__(self, deadline: float, clock: Callable[[], float]) -> None:
        self.deadline = deadline
        self.clock = clock
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self.expired = False
        self._timer = threading.Timer(self.remaining(), self._expire)
        self._timer.daemon = True

    def remaining(self) -> float:
        """Return a positive budget or reject work after expiry."""

        remaining = self.deadline - self.clock()
        if self.expired or remaining <= 0:
            raise TimeoutError("Jira request exceeded the total timeout.")
        return remaining

    def start(self) -> None:
        """Start the socket cancellation watchdog."""

        self._timer.start()

    def finish(self) -> None:
        """Stop and join the watchdog before leaving an attempt."""

        self._timer.cancel()
        self._timer.join()

    @staticmethod
    def _close_socket(connection: socket.socket) -> None:
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()

    def _expire(self) -> None:
        with self._lock:
            self.expired = True
            connections = tuple(self._sockets)
        for connection in connections:
            self._close_socket(connection)

    def register(self, connection: socket.socket) -> None:
        """Track a socket before connect, tunnel, handshake, or request I/O."""

        with self._lock:
            expired = self.expired or self.clock() >= self.deadline
            if not expired:
                self._sockets.append(connection)
        if expired:
            self._close_socket(connection)
            raise TimeoutError("Jira request exceeded the total timeout.")

    def _resolve(self, host: str, port: int) -> list[Any]:
        if not _DNS_SLOTS.acquire(timeout=self.remaining()):
            raise TimeoutError("Jira name resolution exceeded the total timeout.")
        result: Future[list[Any]] = Future()

        def resolve() -> None:
            try:
                result.set_result(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
            except Exception as error:
                result.set_exception(error)
            finally:
                _DNS_SLOTS.release()

        worker = threading.Thread(target=resolve, name="jira-dns", daemon=True)
        try:
            worker.start()
        except Exception:
            _DNS_SLOTS.release()
            raise
        try:
            return result.result(timeout=self.remaining())
        except FutureTimeoutError as error:
            raise TimeoutError("Jira name resolution exceeded the total timeout.") from error

    def connect(
        self,
        address: tuple[str, int],
        timeout: object = None,
        source_address: tuple[str, int] | None = None,
    ) -> socket.socket:
        """Resolve and connect without extending the attempt's total budget."""

        del timeout
        last_error: OSError | None = None
        for family, sock_type, protocol, _, target in self._resolve(*address):
            connection = socket.socket(family, sock_type, protocol)
            try:
                self.register(connection)
                connection.settimeout(self.remaining())
                if source_address is not None:
                    connection.bind(source_address)
                connection.connect(target)
                self.remaining()
                return connection
            except OSError as error:
                connection.close()
                last_error = error
                self.remaining()
        if last_error is not None:
            raise last_error
        raise OSError("Jira name resolution returned no addresses.")


class _DeadlineHTTPConnection(http.client.HTTPConnection):
    """Keep HTTP connection and header I/O under the active attempt deadline."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _ACTIVE_DEADLINE.get().connect


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    """Register TLS sockets before beginning a potentially blocking handshake."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._deadline = _ACTIVE_DEADLINE.get()
        self._create_connection = self._deadline.connect

    def connect(self) -> None:
        """Connect through any proxy tunnel, then perform a bounded handshake."""

        http.client.HTTPConnection.connect(self)
        assert self.sock is not None
        self.sock.settimeout(self._deadline.remaining())
        self.sock = self._context.wrap_socket(
            self.sock,
            server_hostname=self._tunnel_host or self.host,
            do_handshake_on_connect=False,
        )
        self._deadline.register(self.sock)
        self.sock.do_handshake()
        self._deadline.remaining()


class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
    """Use deadline-aware HTTP connections, including redirected requests."""

    def http_request(self, request: urllib.request.Request) -> urllib.request.Request:
        request.timeout = _ACTIVE_DEADLINE.get().remaining()
        return super().http_request(request)

    def http_open(self, request: urllib.request.Request) -> Any:
        return self.do_open(_DeadlineHTTPConnection, request)


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    """Preserve urllib TLS and proxy policy while sharing the attempt budget."""

    def https_request(self, request: urllib.request.Request) -> urllib.request.Request:
        request.timeout = _ACTIVE_DEADLINE.get().remaining()
        return super().https_request(request)

    def https_open(self, request: urllib.request.Request) -> Any:
        return self.do_open(
            _DeadlineHTTPSConnection,
            request,
            context=self._context,
        )


def _url_origin(url: str) -> tuple[str, str | None, int | None]:
    """Return a normalized URL origin with effective default ports."""

    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise TransportError(
            "URL does not contain a valid HTTP(S) origin.",
            retryable=False,
        ) from error
    scheme = parsed.scheme.lower()
    if port is None:
        port = {"http": 80, "https": 443}.get(scheme)
    hostname = parsed.hostname.lower() if parsed.hostname else None
    return scheme, hostname, port


def _is_retryable_url_error(error: urllib.error.URLError) -> bool:
    """Return whether a URL failure has an explicitly transient cause."""

    reason = error.reason
    if isinstance(reason, ssl.SSLEOFError):
        return True
    if isinstance(reason, ssl.SSLError):
        return False
    if isinstance(reason, (TimeoutError, ConnectionError)):
        return True
    if isinstance(reason, socket.gaierror):
        return reason.errno == socket.EAI_AGAIN
    return isinstance(reason, OSError) and reason.errno in {
        errno.ECONNABORTED,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ENETRESET,
        errno.ENETUNREACH,
        errno.ETIMEDOUT,
    }


def _set_response_socket_timeout(response: Any, timeout: float) -> None:
    """Tighten urllib's socket timeout to the remaining total deadline."""

    response_socket = getattr(
        getattr(getattr(response, "fp", None), "raw", None),
        "_sock",
        None,
    )
    if response_socket is not None:
        response_socket.settimeout(timeout)


class _DeadlineStream:
    """Expose bounded reads under one complete-response deadline."""

    def __init__(
        self,
        response: BinaryIO,
        deadline: float,
        clock: Callable[[], float],
    ) -> None:
        self._response = response
        self._deadline = deadline
        self._clock = clock

    def read(self, amount: int = -1) -> bytes:
        """Read bytes without allowing socket progress to extend the deadline."""

        if amount < 0:
            chunks: list[bytes] = []
            while True:
                chunk = self.read(RESPONSE_CHUNK_BYTES)
                if not chunk:
                    return b"".join(chunks)
                chunks.append(chunk)
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError("Jira response exceeded the total timeout.")
        _set_response_socket_timeout(self._response, remaining)
        read_once = getattr(self._response, "read1", self._response.read)
        try:
            chunk = read_once(amount)
        except TimeoutError as error:
            raise TimeoutError(
                "Jira response exceeded the total timeout."
            ) from error
        if self._clock() > self._deadline:
            raise TimeoutError("Jira response exceeded the total timeout.")
        return chunk


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow redirects only within the configured Jira origin."""

    def __init__(self, trusted_origin: tuple[str, str | None, int | None]) -> None:
        super().__init__()
        self._trusted_origin = trusted_origin

    def redirect_request(
        self,
        request: urllib.request.Request,
        response: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request | None:
        """Reject a redirect before opening a target on another origin."""

        if _url_origin(new_url) != self._trusted_origin:
            raise urllib.error.HTTPError(
                request.full_url,
                code,
                "Cross-origin redirect blocked",
                headers,
                response,
            )
        return super().redirect_request(
            request,
            response,
            code,
            message,
            headers,
            new_url,
        )


class HttpTransport:
    """Execute Jira requests and retry only transient failures."""

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        opener: Callable[..., Any] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base_url = config.base_url.rstrip("/")
        self._pat = config.pat
        self._timeout = config.request_timeout_seconds
        self._max_retries = config.max_retries
        self._backoff = config.retry_backoff_seconds
        self._sleeper = sleeper
        self._clock = clock
        self._ssl_context = ssl.create_default_context()
        self._opener = opener or self._build_default_opener()

    def request_json(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, object] | None = None,
        query: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Execute one request and require a JSON object response."""

        url = self._build_url(path, query=query)
        payload = json.dumps(body).encode("utf-8") if body is not None else None

        def operation(deadline: float) -> dict[str, object]:
            request = self._build_request(method, url, payload)
            with self._open_response(request, deadline) as response:
                raw_payload = self._read_json_response(response, deadline)
            try:
                decoded = strict_json_loads(raw_payload)
            except (UnicodeDecodeError, ValueError) as error:
                detail = self._sanitize_public_text(str(error))
                raise TransportError(
                    f"Jira returned malformed JSON for a {method} request: {detail}",
                    retryable=False,
                ) from error
            if not isinstance(decoded, dict):
                raise TransportError(
                    f"Jira returned a non-object JSON response for a {method} request.",
                    retryable=False,
                )
            return decoded

        return self._execute_public(
            operation,
            operation_name=f"{method} Jira request",
        )

    def consume_stream(
        self,
        url: str,
        consumer: Callable[[BinaryIO, Mapping[str, str]], _Result],
    ) -> _Result:
        """Open a trusted binary URL and let a consumer process the stream."""

        try:
            trusted_url = self._trusted_absolute_url(url)
        except TransportError as error:
            raise self._redacted_error(error) from error

        def operation(deadline: float) -> _Result:
            request = self._build_request("GET", trusted_url, None, accept="*/*")
            with self._open_response(request, deadline) as response:
                headers = {
                    str(key): str(value)
                    for key, value in response.headers.items()
                }
                stream = _DeadlineStream(response, deadline, self._clock)
                return consumer(stream, headers)  # type: ignore[arg-type]

        return self._execute_public(operation, operation_name="GET attachment")

    @contextmanager
    def _open_response(
        self,
        request: urllib.request.Request,
        deadline: float,
    ) -> Iterator[Any]:
        """Apply one cancellation boundary to open, redirects, and response reads."""

        state = _AttemptDeadline(deadline, self._clock)
        token = _ACTIVE_DEADLINE.set(state)
        state.start()
        try:
            with self._opener(
                request,
                timeout=state.remaining(),
                context=self._ssl_context,
            ) as response:
                state.remaining()
                yield response
                state.remaining()
        except Exception as error:
            if state.expired or self._clock() >= deadline:
                raise TimeoutError("Jira request exceeded the total timeout.") from error
            raise
        finally:
            state.finish()
            _ACTIVE_DEADLINE.reset(token)

    def _execute_public(
        self,
        operation: Callable[[float], _Result],
        *,
        operation_name: str,
    ) -> _Result:
        """Execute and redact the complete public transport failure."""

        try:
            return self._execute(operation, operation_name=operation_name)
        except TransportError as error:
            raise self._redacted_error(error) from error

    def _redacted_error(self, error: TransportError) -> TransportError:
        """Copy one transport failure with its complete message redacted."""

        return TransportError(
            redact_sensitive_message(error, self._pat),
            http_status=error.http_status,
            retryable=error.retryable,
        )

    def _execute(
        self,
        operation: Callable[[float], _Result],
        *,
        operation_name: str,
    ) -> _Result:
        """Run one complete operation with transient-only retries."""

        for attempt in range(self._max_retries + 1):
            deadline = self._clock() + self._timeout
            try:
                return operation(deadline)
            except urllib.error.HTTPError as error:
                retryable = error.code == 429 or 500 <= error.code <= 599
                if retryable and attempt < self._max_retries:
                    delay = self._retry_delay(error.headers, attempt)
                    error.close()
                    self._sleeper(delay)
                    continue
                try:
                    message = self._http_error_message(error, deadline)
                finally:
                    error.close()
                raise TransportError(
                    f"{operation_name} failed: {message}",
                    http_status=error.code,
                    retryable=retryable,
                ) from error
            except urllib.error.URLError as error:
                retryable = _is_retryable_url_error(error)
                if retryable and attempt < self._max_retries:
                    self._sleeper(self._retry_delay(None, attempt))
                    continue
                detail = self._sanitize_public_text(str(error))
                raise TransportError(
                    f"{operation_name} failed: {detail or 'URL error.'}",
                    retryable=retryable,
                ) from error
            except ssl.SSLEOFError as error:
                if attempt < self._max_retries:
                    self._sleeper(self._retry_delay(None, attempt))
                    continue
                raise TransportError(
                    f"{operation_name} failed after retries: TLS stream ended early.",
                    retryable=True,
                ) from error
            except ssl.SSLError as error:
                raise TransportError(
                    f"{operation_name} failed: permanent TLS error.",
                    retryable=False,
                ) from error
            except (
                TimeoutError,
                ConnectionError,
                http.client.HTTPException,
            ) as error:
                if attempt < self._max_retries:
                    self._sleeper(self._retry_delay(None, attempt))
                    continue
                detail = self._sanitize_public_text(str(error))
                raise TransportError(
                    f"{operation_name} failed after retries: "
                    f"{detail or 'transport error.'}",
                    retryable=True,
                ) from error

        raise AssertionError("Retry loop exited unexpectedly.")

    def _remaining_timeout(self, deadline: float) -> float:
        """Return positive time remaining in the current request attempt."""

        remaining = deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError("Jira request exceeded the total timeout.")
        return remaining

    def _build_url(
        self,
        path: str,
        *,
        query: Mapping[str, object] | None,
    ) -> str:
        """Build one Jira URL from an endpoint path and non-JQL query data."""

        if not path.startswith("/"):
            raise ValueError(f"Jira endpoint path must start with '/': {path}")
        url = f"{self._base_url}{path}"
        if query:
            url = f"{url}?{urllib.parse.urlencode(query, doseq=True)}"
        return url

    def _read_json_response(self, response: BinaryIO, deadline: float) -> bytes:
        """Read one JSON response under byte and elapsed-time limits."""

        stream = _DeadlineStream(response, deadline, self._clock)
        chunks: list[bytes] = []
        byte_count = 0
        while True:
            chunk = stream.read(
                min(RESPONSE_CHUNK_BYTES, MAX_JSON_RESPONSE_BYTES + 1 - byte_count)
            )
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
            byte_count += len(chunk)
            if byte_count > MAX_JSON_RESPONSE_BYTES:
                raise TransportError(
                    "Jira JSON response exceeds the size limit.",
                    retryable=False,
                )

    def _trusted_absolute_url(self, url: str) -> str:
        """Require attachment URLs to use the configured Jira origin."""

        try:
            parsed = urllib.parse.urlsplit(url)
        except ValueError as error:
            raise TransportError(
                "Attachment URL is not a valid HTTP(S) URL.",
                retryable=False,
            ) from error
        if not parsed.scheme:
            if not url.startswith("/"):
                raise TransportError(
                    "Relative attachment URL must start with '/'.",
                    retryable=False,
                )
            return self._build_url(url, query=None)
        if _url_origin(url) != _url_origin(self._base_url):
            raise TransportError(
                "Attachment URL does not belong to the configured Jira origin.",
                retryable=False,
            )
        if parsed.username or parsed.password:
            raise TransportError(
                "Attachment URL must not contain credentials.",
                retryable=False,
            )
        return url

    def _build_request(
        self,
        method: str,
        url: str,
        payload: bytes | None,
        *,
        accept: str = "application/json",
    ) -> urllib.request.Request:
        """Build one authenticated request."""

        request = urllib.request.Request(url, data=payload, method=method)
        request.add_unredirected_header("Authorization", f"Bearer {self._pat}")
        request.add_header("Accept", accept)
        if payload is not None:
            request.add_header("Content-Type", "application/json")
        return request

    def _build_default_opener(self) -> Callable[..., Any]:
        """Build the default opener with same-origin redirect enforcement."""

        trusted_origin = _url_origin(self._base_url)
        proxy_handler = (
            urllib.request.ProxyHandler({})
            if trusted_origin[1] in LOOPBACK_HOSTS
            else urllib.request.ProxyHandler()
        )
        opener = urllib.request.build_opener(
            proxy_handler,
            _SameOriginRedirectHandler(trusted_origin),
            _DeadlineHTTPHandler(),
            _DeadlineHTTPSHandler(context=self._ssl_context),
        )

        def open_request(
            request: urllib.request.Request,
            *,
            timeout: float,
            context: ssl.SSLContext,
        ) -> Any:
            del context
            return opener.open(request, timeout=timeout)

        return open_request

    def _retry_delay(
        self,
        headers: Mapping[str, str] | None,
        attempt: int,
    ) -> float:
        """Resolve Retry-After or bounded exponential backoff."""

        retry_after = headers.get("Retry-After") if headers is not None else None
        if retry_after:
            delay = self._parse_retry_after(retry_after)
            if delay is not None:
                return min(max(delay, 0.0), MAX_RETRY_DELAY_SECONDS)
        delay = self._backoff * (2**attempt)
        return min(delay, MAX_RETRY_DELAY_SECONDS)

    @staticmethod
    def _parse_retry_after(value: str) -> float | None:
        """Parse Retry-After seconds or an HTTP date."""

        try:
            delay = float(value)
            return delay if math.isfinite(delay) else None
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return retry_at.timestamp() - time.time()

    def _http_error_message(
        self,
        error: urllib.error.HTTPError,
        deadline: float,
    ) -> str:
        """Drain a bounded error body and return only the HTTP status."""

        try:
            _DeadlineStream(error, deadline, self._clock).read(
                MAX_HTTP_ERROR_TEXT_CHARS
            )
        except Exception:
            pass
        return self._sanitize_public_text(f"HTTP {error.code}")

    def _sanitize_public_text(self, value: str) -> str:
        """Return bounded single-line text without the configured PAT."""

        return redact_sensitive_message(value, self._pat)[
            :MAX_HTTP_ERROR_TEXT_CHARS
        ]