"""Website-backed release discovery for installed Tech Connector builds."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable
from urllib.request import Request, urlopen


DEFAULT_RELEASE_STATUS_URL = "https://theentireworld.net/?rest_route=/tew-beta/v1/status"
DEFAULT_DOWNLOAD_PAGE_URL = "https://theentireworld.net/tools/#download"


@dataclass(frozen=True)
class PublishedRelease:
    version: str
    notes: tuple[str, ...]
    download_page_url: str
    published_at: str = ""
    commit: str = ""


@dataclass(frozen=True)
class ReleaseUpdateCheck:
    ok: bool
    installed_version: str
    release: PublishedRelease | None = None
    update_available: bool = False
    message: str = ""


def _version_key(value: str) -> tuple[int, int, int, int, tuple[tuple[int, Any], ...]]:
    """Return a stable comparison key for v6.7, 6.7-beta.3, and patch releases."""
    text = str(value or "").strip().lstrip("vV")
    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?", text)
    if not match:
        return (0, 0, 0, 0, ())
    major, minor, patch = (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))
    prerelease = match.group(4) or ""
    if not prerelease:
        return (major, minor, patch, 1, ())
    tokens: list[tuple[int, Any]] = []
    for token in prerelease.split("."):
        token_match = re.match(r"^([A-Za-z-]*)(\d*)$", token)
        if token_match:
            label, number = token_match.groups()
            tokens.append((0, label.casefold()))
            if number:
                tokens.append((1, int(number)))
        elif token.isdigit():
            tokens.append((1, int(token)))
        else:
            tokens.append((0, token.casefold()))
    return (major, minor, patch, 0, tuple(tokens))


def is_newer_version(candidate: str, installed: str) -> bool:
    return _version_key(candidate) > _version_key(installed)


def should_notify_about_release(result: ReleaseUpdateCheck, last_notified_version: str = "") -> bool:
    """Return whether a successful update check represents a new user-visible release."""
    if not result.ok or not result.update_available or result.release is None:
        return False
    return _version_key(result.release.version) != _version_key(last_notified_version)


class WebsiteReleaseChecker:
    def __init__(
        self,
        endpoint: str = DEFAULT_RELEASE_STATUS_URL,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        self.endpoint = str(endpoint)
        self.opener = opener

    def check(self, installed_version: str, *, timeout: float = 8.0) -> ReleaseUpdateCheck:
        try:
            request = Request(
                self.endpoint,
                headers={"Accept": "application/json", "User-Agent": "TechConnector-UpdateCheck/6.7"},
            )
            with self.opener(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Release service returned an invalid response.")
            version = str(payload.get("version") or payload.get("latest_version") or "").strip()
            if not version:
                raise ValueError("The website has not published release metadata yet.")
            raw_notes = payload.get("release_notes") or payload.get("notes") or []
            if isinstance(raw_notes, str):
                notes = tuple(line.strip(" -\t") for line in raw_notes.splitlines() if line.strip())
            elif isinstance(raw_notes, list):
                notes = tuple(str(item).strip() for item in raw_notes if str(item).strip())
            else:
                notes = ()
            release = PublishedRelease(
                version=version,
                notes=notes,
                download_page_url=str(payload.get("download_page_url") or DEFAULT_DOWNLOAD_PAGE_URL),
                published_at=str(payload.get("published_at") or ""),
                commit=str(payload.get("commit") or ""),
            )
            available = is_newer_version(version, installed_version)
            return ReleaseUpdateCheck(
                ok=True,
                installed_version=str(installed_version),
                release=release,
                update_available=available,
                message="A newer Tech Connector build is available." if available else "Tech Connector is current.",
            )
        except Exception as exc:
            return ReleaseUpdateCheck(
                ok=False,
                installed_version=str(installed_version),
                message=str(exc) or "The release service could not be reached.",
            )
