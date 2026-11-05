"""Snapshot names and links from versioned official DCC API indexes.

Only public symbol names and their official URLs are stored. No documentation
body or method descriptions are mirrored. Refresh intentionally, then review
the generated counts before publishing the static website guide.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen


SOURCES = (
    ("maya", "commands", "2026", "https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/index_all.html"),
    ("maya", "commands", "2022", "https://help.autodesk.com/cloudhelp/2022/ENU/Maya-Tech-Docs/CommandsPython/index_all.html"),
    ("maya", "OpenMaya classes", "2026", "https://help.autodesk.com/cloudhelp/2026/ENU/MAYA-API-REF/py_ref/namespace_open_maya.html"),
    ("unreal", "Python types", "5.8", "https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/?application_version=5.8"),
    ("unreal", "Python types", "4.27", "https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/?application_version=4.27"),
    ("houdini", "HOM symbols", "current", "https://www.sidefx.com/docs/houdini/hom/hou/index.html"),
    ("motionbuilder", "Python classes", "2026", "https://help.autodesk.com/cloudhelp/2026/ENU/MOBU-PYTHON-API-REF/classes.html"),
    ("blender", "bpy classes", "4.5", "https://docs.blender.org/api/4.5/bpy.types.html"),
    ("blender", "bpy operators", "4.5", "https://docs.blender.org/api/4.5/bpy.ops.html"),
    ("substance_painter", "Python members", "current", "https://experienceleague.adobe.com/en/docs/substance-3d-dev/painter-python/api/genindex"),
    ("gimp", "Gimp classes and functions", "3.0", "https://developer.gimp.org/api/3.0/libgimp/"),
    ("gimp", "GimpUi classes and functions", "3.0", "https://developer.gimp.org/api/3.0/libgimpui/"),
)

OTHER_HOST_ROOTS = (
    ("3dsmax", "pymxs", "Autodesk 3ds Max 2026 Python", "https://help.autodesk.com/cloudhelp/2026/ENU/MAXDEV-Python/files/MAXDEV_Python_about_the_3ds_max_python_api_html.html"),
    ("blender", "bpy", "Blender 4.5 Python API", "https://docs.blender.org/api/4.5/"),
    ("substance_painter", "substance_painter", "Adobe Substance 3D Painter Python API", "https://experienceleague.adobe.com/en/docs/substance-3d-dev/painter-python/substance-3d-painter-python"),
    ("unity", "UnityEngine", "Unity 6 C# Scripting API", "https://docs.unity3d.com/6000.0/Documentation/ScriptReference/index.html"),
    ("photoshop", "photoshop", "Adobe Photoshop UXP API", "https://developer.adobe.com/photoshop/uxp/2022/ps-reference/"),
    ("gimp", "Gimp", "GIMP 3 Python API", "https://developer.gimp.org/api/3.0/"),
)


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href:
            self.items.append(("".join(self._text).strip(), self._href))
            self._href = None
            self._text = []


def _versioned_url(base: str, href: str, version: str, host: str) -> str:
    url = urljoin(base, href)
    if host != "unreal":
        return url
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query["application_version"] = version
    # Epic's index still uses .html links, which redirect through an insecure
    # http:// URL. Its canonical public pages omit that suffix.
    path = parts.path[:-5] if parts.path.endswith(".html") else parts.path
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), parts.fragment))


def extract(source: tuple[str, str, str, str], markup: str) -> list[dict[str, str]]:
    host, family, version, base = source
    parser = Links()
    parser.feed(markup)
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for label, href in parser.items:
        label = " ".join(label.split())
        if host == "maya" and family == "commands":
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", label) or not href.endswith(".html"):
                continue
            name = f"maya.cmds.{label}"
        elif host == "maya":
            if not re.fullmatch(r"M[A-Za-z0-9_]+", label) or not href.startswith("class_"):
                continue
            name = f"maya.api.OpenMaya.{label}"
        elif host == "houdini":
            name = label.removesuffix("()")
            if not re.fullmatch(r"hou\.[A-Za-z_][A-Za-z0-9_]*", name):
                continue
            if not href.endswith((".html", "/index.html")):
                continue
        elif host == "blender" and family == "bpy classes":
            if not re.fullmatch(r"bpy\.types\.[A-Za-z_][A-Za-z0-9_]*\.html", href):
                continue
            name = href[:-5]
        elif host == "substance_painter":
            fragment = urlsplit(href).fragment
            if not re.fullmatch(r"substance_painter(?:\.[A-Za-z_][A-Za-z0-9_]*)+", fragment):
                continue
            name = fragment
        elif host == "gimp":
            match = re.fullmatch(r"(class|func)\.([A-Za-z_][A-Za-z0-9_]*)\.html", href)
            if not match:
                continue
            namespace = "GimpUi" if family.startswith("GimpUi") else "Gimp"
            name = f"{namespace}.{match.group(2)}"
        elif host == "motionbuilder":
            if not re.fullmatch(r"FB[A-Za-z0-9_]+", label):
                continue
            if not href.startswith("classpyfbsdk_1_1_") or not href.endswith(".html"):
                continue
            name = f"pyfbsdk.{label}"
        else:
            if not re.fullmatch(r"unreal\.[A-Za-z_][A-Za-z0-9_]*", label):
                continue
            if not href.startswith(("class/", "struct/", "enum/", "native/", "module/", "delegate/")):
                continue
            name = label
        if name in seen:
            continue
        seen.add(name)
        entries.append({"host": host, "family": family, "version": version, "name": name,
                        "url": _versioned_url(base, href, version, host)})
    return entries


def extract_blender_operators(source: tuple[str, str, str, str], markup: str) -> list[dict[str, str]]:
    """Index operators from each official Blender category page."""
    _host, family, version, base = source
    parser = Links()
    parser.feed(markup)
    pages = sorted({
        urljoin(base, href) for _label, href in parser.items
        if re.fullmatch(r"bpy\.ops\.[a-z_]+\.html", href)
    })
    if len(pages) < 50:
        raise RuntimeError(f"Blender operator index unexpectedly sparse: {len(pages)} pages")

    def scan(url: str) -> list[dict[str, str]]:
        with urlopen(Request(url, headers={"User-Agent": "TechConnectorDocsIndex/1.0"}), timeout=35) as response:
            page = response.read().decode("utf-8-sig", errors="replace")
        links = Links()
        links.feed(page)
        result = []
        for _label, href in links.items:
            fragment = urlsplit(href).fragment
            if not re.fullmatch(r"bpy\.ops\.[a-z_]+\.[a-z_][a-z0-9_]*", fragment):
                continue
            result.append({"host": "blender", "family": family, "version": version,
                           "name": fragment, "url": url + "#" + fragment})
        return result

    by_url = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(scan, url): url for url in pages}
        for future in as_completed(futures):
            by_url[futures[future]] = future.result()
    found = {}
    for url in pages:
        for item in by_url[url]:
            found.setdefault(item["name"], item)
    return list(found.values())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    entries: list[dict[str, str]] = []
    counts: dict[str, int] = {}
    for source in SOURCES:
        host, family, version, url = source
        with urlopen(Request(url, headers={"User-Agent": "TechConnectorDocsIndex/1.0"}), timeout=35) as response:
            markup = response.read().decode("utf-8-sig", errors="replace")
        found = extract_blender_operators(source, markup) if host == "blender" and family == "bpy operators" else extract(source, markup)
        if len(found) < (500 if family == "commands" else 100):
            raise RuntimeError(f"Official index unexpectedly sparse: {host} {family} {version}: {len(found)}")
        counts[f"{host}/{family}/{version}"] = len(found)
        entries.extend(found)
    for host, name, label, url in OTHER_HOST_ROOTS:
        entries.append({"host": host, "family": "official API entry point", "version": "see vendor page",
                        "name": name, "label": label, "url": url})
    payload = {"schema": "tech_connector.official_api_name_index.v1",
               "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "sources": [url for _, _, _, url in SOURCES], "counts": counts, "entries": entries}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("Official API names:", counts, "other host roots:", len(OTHER_HOST_ROOTS), "total:", len(entries))


if __name__ == "__main__":
    main()
