"""Explicit image-editor sharing to configured Jira and Discord accounts."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any
from uuid import uuid4

from tech_connector.services.atlassian_service import _auth_header, _base_url

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _multipart(parts: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"techconnector{uuid4().hex}"
    body = bytearray()
    for field, filename, payload, mime_type in parts:
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        disposition = f'Content-Disposition: form-data; name="{field}"'
        if filename:
            disposition += f'; filename="{filename}"'
        body.extend((disposition + "\r\n").encode("utf-8"))
        body.extend(f"Content-Type: {mime_type}\r\n\r\n".encode("ascii"))
        body.extend(payload)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("ascii"))
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _valid_png(image_png: bytes) -> bool:
    return isinstance(image_png, bytes) and image_png.startswith(_PNG_SIGNATURE)


def attach_png_to_jira_issue(
    settings: dict[str, Any], issue_key: str, image_png: bytes, *, opener=None,
) -> tuple[bool, str]:
    """Attach a flattened PNG to an existing Jira issue after an explicit user action."""
    key = (issue_key or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*-\d+", key):
        return False, "Enter an existing Jira issue key, such as ART-123."
    if not _valid_png(image_png):
        return False, "The editor could not render a PNG for sharing."
    base = _base_url(settings)
    if not base or not (settings.get("atlassian_email") and settings.get("atlassian_api_token")):
        return False, "Configure your Jira site, email, and API token in Connected Accounts first."
    body, content_type = _multipart([("file", "TechConnectorImage.png", image_png, "image/png")])
    request = urllib.request.Request(
        f"{base}/rest/api/3/issue/{urllib.parse.quote(key)}/attachments",
        data=body, method="POST",
        headers={"Authorization": _auth_header(settings), "Accept": "application/json",
                 "X-Atlassian-Token": "no-check", "Content-Type": content_type},
    )
    try:
        with (opener or urllib.request.urlopen)(request, timeout=30) as response:
            raw = response.read().decode("utf-8", errors="replace")
            status = int(getattr(response, "status", getattr(response, "code", 200)))
        if not 200 <= status < 300:
            return False, f"Jira returned HTTP {status}."
        data = json.loads(raw) if raw.strip() else []
        if not isinstance(data, list) or not data:
            return False, "Jira did not confirm an attachment."
        return True, f"Image attached to {key}."
    except urllib.error.HTTPError as exc:
        return False, f"Jira returned HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:300]}"
    except Exception as exc:
        return False, f"Jira attachment failed: {exc}"


def send_png_to_discord(
    settings: dict[str, Any], image_png: bytes, message: str = "", *, opener=None,
) -> tuple[bool, str]:
    """Post a PNG file to the configured Discord webhook."""
    if not _valid_png(image_png):
        return False, "The editor could not render a PNG for sharing."
    webhook = str(settings.get("discord_webhook_url") or "").strip()
    parsed = urllib.parse.urlparse(webhook)
    if parsed.scheme != "https" or parsed.hostname not in {"discord.com", "discordapp.com"} or not parsed.path.startswith("/api/webhooks/"):
        return False, "Configure a Discord webhook in Connected Accounts first."
    payload = json.dumps({"content": (message or "Image from Tech Connector")[:2000],
                          "username": str(settings.get("discord_username") or "Tech Connector")}).encode("utf-8")
    body, content_type = _multipart([
        ("payload_json", "", payload, "application/json"),
        ("files[0]", "TechConnectorImage.png", image_png, "image/png"),
    ])
    request = urllib.request.Request(webhook, data=body, method="POST", headers={"Content-Type": content_type})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=30) as response:
            status = int(getattr(response, "status", getattr(response, "code", 204)))
            response.read()
        return (True, "Image sent to Discord.") if 200 <= status < 300 else (False, f"Discord returned HTTP {status}.")
    except urllib.error.HTTPError as exc:
        return False, f"Discord returned HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:300]}"
    except Exception as exc:
        return False, f"Discord upload failed: {exc}"
