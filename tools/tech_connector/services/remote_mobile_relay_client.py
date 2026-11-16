"""Outbound HTTPS client for the Tech Connector mobile relay."""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # Host startup checks provide the actionable dependency message.
    InvalidTag = ValueError
    AESGCM = None


class RemoteMobileRelayClient:
    def __init__(self, app_service, *, base_url: str, session=None) -> None:
        parsed = urlparse(str(base_url or "").strip())
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("Mobile relay must use a credential-free HTTPS URL.")
        self.app_service = app_service
        self.command_service = app_service.command_service
        self.base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
        self._http = session or requests.Session()
        self._session_id = ""
        self._desktop_credential = ""
        self._pairing_url = ""
        self._encryption_key = b""
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error = ""

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._session_id)

    @property
    def pairing_url(self) -> str:
        return self._pairing_url

    @property
    def last_error(self) -> str:
        return self._last_error

    def start(self) -> str:
        if self.is_running:
            return self._pairing_url
        if AESGCM is None:
            raise RuntimeError("Remote mobile encryption requires the cryptography runtime dependency.")
        access_token = (
            self.app_service.licensing_activation_client()
            .access_token_for_authenticated_service()
        )
        response = self._http.request(
            "POST",
            f"{self.base_url}/sessions",
            headers=self._headers(access_token),
            json={"workstation_name": socket.gethostname()},
            timeout=12,
            allow_redirects=False,
        )
        payload = self._json_response(response)
        self._session_id = str(payload.get("session_id") or "")
        self._desktop_credential = str(payload.get("desktop_credential") or "")
        pairing_url = str(payload.get("pairing_url") or "")
        if not self._session_id or not self._desktop_credential or not pairing_url:
            raise RuntimeError("Mobile relay returned an incomplete session.")
        self._encryption_key = os.urandom(32)
        separator = "&" if "#" in pairing_url else "#"
        self._pairing_url = f"{pairing_url}{separator}k={self._b64url(self._encryption_key)}"
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, name="tc-mobile-relay", daemon=True)
        self._thread.start()
        return self._pairing_url

    def stop(self) -> None:
        self._stop_event.set()
        session_id, credential = self._session_id, self._desktop_credential
        self._session_id = ""
        self._desktop_credential = ""
        self._pairing_url = ""
        self._encryption_key = b""
        if session_id and credential:
            try:
                self._http.request(
                    "DELETE",
                    f"{self.base_url}/sessions/{session_id}",
                    headers=self._headers(credential),
                    timeout=5,
                    allow_redirects=False,
                )
            except requests.RequestException:
                pass
        self._thread = None

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set() and self._session_id:
            try:
                response = self._http.request(
                    "GET",
                    f"{self.base_url}/sessions/{self._session_id}/desktop/requests",
                    params={"wait": 20},
                    headers=self._headers(self._desktop_credential),
                    timeout=28,
                    allow_redirects=False,
                )
                payload = self._json_response(response)
                envelope = payload.get("request")
                if not isinstance(envelope, dict):
                    continue
                request_id = str(envelope.get("request_id") or "")
                encrypted_request = envelope.get("request") or {}
                request = self._decrypt(encrypted_request)
                relay_response = self._encrypt(self._dispatch(request))
                self._http.request(
                    "POST",
                    f"{self.base_url}/sessions/{self._session_id}/desktop/responses/{request_id}",
                    headers=self._headers(self._desktop_credential),
                    json=relay_response,
                    timeout=12,
                    allow_redirects=False,
                ).raise_for_status()
                self._last_error = ""
            except requests.RequestException as exc:
                self._last_error = str(exc)
                self._stop_event.wait(2.0)
            except Exception as exc:
                self._last_error = str(exc)
                self._stop_event.wait(1.0)

    def _dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        method = str(request.get("method") or "GET").upper()
        parsed = urlparse(str(request.get("path") or ""))
        path = parsed.path
        query = parse_qs(parsed.query)
        body = request.get("body")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except ValueError:
                body = {}
        body = body if isinstance(body, dict) else {}
        try:
            if method == "POST" and path == "/api/command":
                result = self.command_service.execute(
                    str(body.get("command") or ""), body.get("payload") or {},
                )
            elif method == "GET" and path == "/api/status":
                result = self.command_service.execute("retrieve_status")
            elif method == "GET" and path == "/api/jobs":
                result = self.command_service.execute("list_jobs", {
                    "limit": query.get("limit", ["50"])[0],
                    "state": query.get("state", ["all"])[0],
                })
            elif method == "GET" and path == "/api/job":
                result = self.command_service.execute("get_job", {"job_id": query.get("job_id", [""])[0]})
            elif method == "GET" and path == "/api/pipelines":
                result = self.command_service.execute("list_pipelines", {"query": query.get("query", [""])[0]})
            elif method == "GET" and path == "/api/pipeline-graph":
                result = self.command_service.execute("get_pipeline_graph", {"pipeline_id": query.get("pipeline_id", [""])[0]})
            elif method == "GET" and path == "/api/node-catalog":
                result = self.command_service.execute("list_node_catalog", {
                    "query": query.get("query", [""])[0], "package": query.get("package", [""])[0],
                })
            elif method == "GET" and path == "/api/applications":
                result = self.command_service.execute("list_applications")
            elif method == "GET" and path == "/api/application-progress":
                result = self.command_service.execute("application_progress", {
                    "application_id": query.get("application_id", ["tech_connector"])[0],
                })
            elif method == "GET" and path == "/api/events":
                result = self.command_service.execute("recent_events", {
                    "limit": query.get("limit", ["100"])[0],
                    "after_event_id": query.get("after_event_id", [""])[0],
                })
            elif method == "GET" and path == "/api/screen.png":
                data = self.command_service.screen_png_bytes(query.get("target", ["desktop"])[0])
                if not data:
                    return {"status": 503, "content_type": "application/json", "body": {"ok": False, "error": "Screen capture unavailable"}}
                return {
                    "status": 200,
                    "content_type": "image/png",
                    "body": base64.b64encode(data).decode("ascii"),
                }
            else:
                return {"status": 404, "content_type": "application/json", "body": {"ok": False, "error": "Not found"}}
            return {"status": 200, "content_type": "application/json", "body": result}
        except Exception as exc:
            return {"status": 500, "content_type": "application/json", "body": {"ok": False, "error": str(exc)[:500]}}

    def _encrypt(self, payload: dict[str, Any]) -> dict[str, str]:
        if AESGCM is None:
            raise RuntimeError("Remote mobile encryption requires the cryptography runtime dependency.")
        if len(self._encryption_key) != 32:
            raise RuntimeError("Mobile relay encryption is not initialized.")
        nonce = os.urandom(12)
        plaintext = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ciphertext = AESGCM(self._encryption_key).encrypt(nonce, plaintext, None)
        return {"nonce": self._b64url(nonce), "ciphertext": self._b64url(ciphertext)}

    def _decrypt(self, envelope: dict[str, Any]) -> dict[str, Any]:
        if AESGCM is None:
            raise RuntimeError("Remote mobile encryption requires the cryptography runtime dependency.")
        if len(self._encryption_key) != 32:
            raise RuntimeError("Mobile relay encryption is not initialized.")
        try:
            nonce = self._b64url_decode(str(envelope["nonce"]))
            ciphertext = self._b64url_decode(str(envelope["ciphertext"]))
            plaintext = AESGCM(self._encryption_key).decrypt(nonce, ciphertext, None)
            payload = json.loads(plaintext.decode("utf-8"))
        except (KeyError, ValueError, TypeError, InvalidTag) as exc:
            raise RuntimeError("Mobile relay payload could not be authenticated.") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Mobile relay payload is invalid.")
        return payload

    @staticmethod
    def _b64url(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    @staticmethod
    def _b64url_decode(value: str) -> bytes:
        encoded = str(value or "")
        if not encoded or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
            raise ValueError("Invalid Base64URL value.")
        decoded = base64.urlsafe_b64decode(encoded + ("=" * (-len(encoded) % 4)))
        # Reject alternate spellings created by non-zero unused padding bits.
        # The authenticated bytes may be identical, but accepting a changed
        # envelope string makes transport tampering ambiguous and audit logs
        # unreliable.
        if RemoteMobileRelayClient._b64url(decoded) != encoded:
            raise ValueError("Non-canonical Base64URL value.")
        return decoded

    @staticmethod
    def _headers(credential: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {credential}",
            "Accept": "application/json",
            "User-Agent": "TechConnector-MobileRelay/1",
        }

    @staticmethod
    def _json_response(response) -> dict[str, Any]:
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Mobile relay returned invalid JSON.")
        return payload
