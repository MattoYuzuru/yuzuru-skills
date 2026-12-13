"""Zero-dependency stdlib HTTPS and loopback CDP transport for Central University LMS."""

from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import socket
import ssl
import struct
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from lms_core import (
    API_BASE,
    MAX_ATTACHMENT_BYTES,
    LmsError,
    cookiejar_to_lms_cookies,
    filter_lms_cookies,
    resolve_cdp_url,
    resolve_lms_url,
    resolve_presigned_url,
    resolve_state_path,
    storage_state_to_cookiejar,
    write_private_json,
)


RETRYABLE_GET_STATUSES = {502, 503, 504}
ALLOWED_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def build_ssl_context() -> ssl.SSLContext:
    """Create a strictly verified TLS context, honoring explicit CA bundle env vars."""
    for env_name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"):
        candidate = os.environ.get(env_name)
        if candidate and Path(candidate).expanduser().is_file():
            return ssl.create_default_context(cafile=str(Path(candidate).expanduser()))
    return ssl.create_default_context()


class _RejectApiRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirects on authenticated LMS API calls to prevent cross-origin token leaks."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        parsed = urllib.parse.urlsplit(urllib.parse.urljoin(req.full_url, newurl))
        expected = urllib.parse.urlsplit(API_BASE)
        if parsed.scheme != "https" or parsed.netloc != expected.netloc:
            if parsed.netloc.endswith("centraluniversity.ru"):
                raise LmsError("reauth_required", "LMS session expired or redirected to SSO. Re-authenticate first.")
            raise LmsError("invalid_target", f"Blocked cross-origin redirect from LMS API to {parsed.netloc!r}.")
        raise LmsError("reauth_required", "LMS API redirected unexpectedly. Re-authenticate and try again.")


class _SafePresignedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS presigned redirects only to validated non-private origins, with no LMS cookies."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        safe_url = resolve_presigned_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, safe_url)


def _ws_recv_frame(sock: socket.socket) -> tuple[int, bytes]:
    def recv_exact(size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            part = sock.recv(size - len(chunks))
            if not part:
                raise LmsError("cdp_error", "CDP WebSocket closed before response completed.")
            chunks.extend(part)
        return bytes(chunks)

    b1, b2 = recv_exact(2)
    fin = bool(b1 & 0x80)
    opcode = b1 & 0x0F
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", recv_exact(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", recv_exact(8))[0]
    if b2 & 0x80:
        mask = recv_exact(4)
        payload = bytes(b ^ mask[idx % 4] for idx, b in enumerate(recv_exact(length)))
    else:
        payload = recv_exact(length)
    return (opcode | (0x80 if fin else 0)), payload


def _ws_send_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    mask = os.urandom(4)
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask)
    masked = bytes(b ^ mask[idx % 4] for idx, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _cdp_rpc(ws_url: str, method: str, *, req_id: int = 1, timeout: float = 3.0) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(ws_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "ws" or host not in {"127.0.0.1", "localhost", "::1"} or not parsed.port:
        raise LmsError("invalid_target", "CDP WebSocket URL must target loopback ws:// only.")
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    sock = socket.create_connection((host, parsed.port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parsed.netloc}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise LmsError("cdp_error", "CDP WebSocket handshake failed.")
            buf += chunk
            if len(buf) > 32768:
                raise LmsError("cdp_error", "CDP WebSocket handshake response too large.")
        status_line = buf.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        if " 101 " not in status_line:
            raise LmsError("cdp_error", f"Unexpected CDP WebSocket handshake status: {status_line}")

        _ws_send_frame(sock, 0x1, json.dumps({"id": req_id, "method": method}).encode("utf-8"))
        message_buf = bytearray()
        while True:
            hdr, payload = _ws_recv_frame(sock)
            fin = bool(hdr & 0x80)
            opcode = hdr & 0x0F
            if opcode == 0x8:
                raise LmsError("cdp_error", "CDP WebSocket closed before delivering cookies.")
            if opcode == 0x9:
                _ws_send_frame(sock, 0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in {0x1, 0x0}:
                message_buf.extend(payload)
                if not fin:
                    continue
                msg = json.loads(message_buf.decode("utf-8"))
                message_buf.clear()
                if msg.get("id") == req_id:
                    return msg
    finally:
        try:
            _ws_send_frame(sock, 0x8, b"")
        except Exception:
            pass
        sock.close()


def fetch_cdp_cookies(cdp_url: str, *, timeout: float = 3.0) -> list[dict[str, Any]]:
    """Fetch filtered LMS cookies from a running loopback Chrome DevTools endpoint."""
    origin = resolve_cdp_url(cdp_url)
    # Bypass HTTP_PROXY/HTTPS_PROXY for loopback DevTools connections.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{origin}/json/version", timeout=timeout) as resp:
            version_info = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise LmsError("cdp_unavailable", f"Could not reach CDP endpoint at {origin}: {exc}") from exc
    ws_url = version_info.get("webSocketDebuggerUrl")
    if not isinstance(ws_url, str) or not ws_url:
        raise LmsError("cdp_error", f"CDP endpoint at {origin} did not expose webSocketDebuggerUrl.")
    result = _cdp_rpc(ws_url, "Storage.getCookies", req_id=1, timeout=timeout)
    if result.get("error"):
        result = _cdp_rpc(ws_url, "Network.getAllCookies", req_id=2, timeout=timeout)
    if result.get("error"):
        raise LmsError("cdp_error", f"CDP cookie read failed: {result['error']}")
    raw_cookies = (result.get("result") or {}).get("cookies", [])
    return filter_lms_cookies(raw_cookies)


class LmsHttpClient:
    """Stdlib HTTPS client for my.centraluniversity.ru with origin lock and mutation safety."""

    def __init__(
        self,
        cookie_jar: http.cookiejar.CookieJar,
        *,
        source: str,
        state_path: Path | None = None,
        cdp_url: str | None = None,
        ssl_context: ssl.SSLContext | None = None,
        opener: urllib.request.OpenerDirector | None = None,
        presigned_opener: urllib.request.OpenerDirector | None = None,
    ) -> None:
        self.cookie_jar = cookie_jar
        self.source = source
        self.state_path = state_path
        self.cdp_url = cdp_url
        self.ssl_context = ssl_context or build_ssl_context()
        self.opener = opener or urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self.ssl_context),
            urllib.request.HTTPCookieProcessor(self.cookie_jar),
            _RejectApiRedirectHandler(),
        )
        # Cookie-free opener for presigned S3/CDN downloads and uploads.
        self.presigned_opener = presigned_opener or urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self.ssl_context),
            _SafePresignedRedirectHandler(),
        )

    @classmethod
    def from_storage_state(
        cls,
        path: Path,
        *,
        cdp_url: str | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> LmsHttpClient:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise LmsError("reauth_required", f"Storage state not found: {path}. Run login or sync-session first.") from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise LmsError("invalid_state", f"Could not read storage state {path}: {exc}") from exc
        jar = storage_state_to_cookiejar(payload)
        return cls(jar, source="storage-state", state_path=path, cdp_url=cdp_url, ssl_context=ssl_context)

    @classmethod
    def from_cdp(
        cls,
        cdp_url: str,
        *,
        state_path: Path | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> LmsHttpClient:
        cookies = fetch_cdp_cookies(cdp_url)
        if not cookies:
            raise LmsError("reauth_required", f"No active LMS cookies found in CDP session at {cdp_url}.")
        jar = storage_state_to_cookiejar({"cookies": cookies})
        return cls(jar, source="cdp", state_path=state_path, cdp_url=cdp_url, ssl_context=ssl_context)

    @classmethod
    def resolve(
        cls,
        *,
        storage_state: str | None = None,
        cdp_url: str | None = None,
    ) -> LmsHttpClient:
        """Select session cookies from explicit CDP, storage-state, or env CDP fallback."""
        state_file = resolve_state_path(storage_state, for_write=False)
        env_cdp = os.environ.get("CENTRAL_UNIVERSITY_LMS_CDP_URL")
        effective_cdp = cdp_url or env_cdp

        if cdp_url:
            return cls.from_cdp(cdp_url, state_path=state_file)
        if state_file.exists():
            return cls.from_storage_state(state_file, cdp_url=effective_cdp)
        if effective_cdp:
            return cls.from_cdp(effective_cdp, state_path=resolve_state_path(storage_state, for_write=True))
        raise LmsError(
            "reauth_required",
            f"Storage state not found: {state_file}. Run 'login' or 'sync-session --cdp-url <url>'.",
        )

    def _persist_refreshed_cookies(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            existing = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
        origins = existing.get("origins", []) if isinstance(existing, dict) else []
        write_private_json(
            self.state_path,
            {"cookies": cookiejar_to_lms_cookies(self.cookie_jar), "origins": origins},
        )

    def _single_request(
        self,
        method: str,
        url: str,
        *,
        body: Any = None,
        timeout: float = 30.0,
    ) -> Any:
        headers: dict[str, str] = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if getattr(response, "headers", None) and response.headers.get_all("Set-Cookie"):
                    self._persist_refreshed_cookies()
                if status == 204:
                    return None
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:500]
            finally:
                exc.close()
            if exc.code in {401, 403}:
                raise LmsError("reauth_required", f"{method} {url} -> {exc.code}: {err_body}") from exc
            raise LmsError("api_error", f"{method} {url} -> {exc.code}: {err_body}") from exc
        except LmsError:
            raise
        except urllib.error.URLError as exc:
            raise LmsError("network_error", f"{method} {url} failed: {exc.reason}") from exc

        if not raw.strip():
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LmsError("invalid_response", f"{method} {url} did not return valid JSON.") from exc

    def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        body: Any = None,
        timeout: float = 30.0,
    ) -> Any:
        """Perform an LMS JSON API request with bounded retry for GETs only."""
        upper = method.upper()
        url = resolve_lms_url(path, require_api=True)
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}{urllib.parse.urlencode(filtered, doseq=True)}"

        attempts = 2 if upper == "GET" else 1
        last_exc: LmsError | None = None
        for attempt in range(attempts):
            try:
                return self._single_request(upper, url, body=body, timeout=timeout)
            except LmsError as exc:
                last_exc = exc
                if exc.code == "reauth_required" and self.source == "storage-state" and self.cdp_url and attempt == 0:
                    # Transparently refresh from opt-in CDP session on 401/403 if available.
                    try:
                        cookies = fetch_cdp_cookies(self.cdp_url)
                        if cookies:
                            self.cookie_jar = storage_state_to_cookiejar({"cookies": cookies})
                            self.opener = urllib.request.build_opener(
                                urllib.request.HTTPSHandler(context=self.ssl_context),
                                urllib.request.HTTPCookieProcessor(self.cookie_jar),
                                _RejectApiRedirectHandler(),
                            )
                            self.source = "cdp"
                            return self._single_request(upper, url, body=body, timeout=timeout)
                    except LmsError:
                        pass
                if upper != "GET" or attempt + 1 >= attempts:
                    raise
                transient = exc.code == "network_error" or any(
                    f"-> {code}:" in str(exc) for code in RETRYABLE_GET_STATUSES
                )
                if not transient:
                    raise
        assert last_exc is not None
        raise last_exc

    def get(self, path: str, params: dict[str, object] | None = None, *, timeout: float = 30.0) -> Any:
        return self.request_json("GET", path, params=params, timeout=timeout)

    def mutate(self, method: str, path: str, body: Any = None, *, timeout: float = 30.0) -> Any:
        upper = method.upper()
        if upper not in ALLOWED_WRITE_METHODS:
            raise LmsError("invalid_input", f"Unsupported mutation method: {method}")
        return self.request_json(upper, path, body=body, timeout=timeout)

    def download_presigned(
        self,
        presigned_url: str,
        dest_path: Path,
        *,
        max_bytes: int = MAX_ATTACHMENT_BYTES,
        timeout: float = 60.0,
    ) -> int:
        """Download a presigned attachment without sending LMS cookies."""
        safe_url = resolve_presigned_url(presigned_url)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = dest_path.with_name(f".{dest_path.name}.{os.getpid()}.part")
        total = 0
        request = urllib.request.Request(safe_url, method="GET")
        try:
            with self.presigned_opener.open(request, timeout=timeout) as resp:
                resolve_presigned_url(getattr(resp, "url", safe_url))
                with temp_path.open("wb") as handle:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise LmsError(
                                "attachment_too_large",
                                f"Attachment exceeds {max_bytes} byte download cap.",
                            )
                        handle.write(chunk)
            os.replace(temp_path, dest_path)
            return total
        except urllib.error.HTTPError as exc:
            raise LmsError("download_error", f"Presigned download failed with HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise LmsError("network_error", f"Presigned download failed: {exc.reason}") from exc
        finally:
            temp_path.unlink(missing_ok=True)

    def upload_presigned(
        self,
        presigned_url: str,
        data: bytes,
        *,
        content_type: str,
        content_disposition: str,
        version: str | None,
        timeout: float = 60.0,
    ) -> None:
        """Upload file bytes to a presigned object-storage URL without sending LMS cookies."""
        safe_url = resolve_presigned_url(presigned_url)
        headers: dict[str, str] = {
            "Content-Type": content_type,
            "Content-Disposition": content_disposition,
        }
        if version:
            headers["x-amz-meta-version"] = str(version)
        request = urllib.request.Request(safe_url, data=data, headers=headers, method="PUT")
        try:
            with self.presigned_opener.open(request, timeout=timeout) as resp:
                if getattr(resp, "status", 200) >= 400:
                    raise LmsError("upload_error", f"Presigned upload returned HTTP {resp.status}.")
        except urllib.error.HTTPError as exc:
            raise LmsError("upload_error", f"Presigned upload failed with HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise LmsError("network_error", f"Presigned upload failed: {exc.reason}") from exc
