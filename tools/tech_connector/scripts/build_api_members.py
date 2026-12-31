"""Build versioned API name/link shards from public metadata, without importing SDKs."""
import argparse
from collections import Counter
import concurrent.futures
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
import zlib

DOCS = Path(__file__).resolve().parents[1] / "docs"
EPIC = "https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/"
AUTODESK = "https://help.autodesk.com/cloudhelp/2026/ENU/"
DOXYGEN = {
    "max": ("MAXDEV-CPP-API-REF/", {"functions": 27}),
    "maya": ("MAYA-API-REF/py_ref/", {"functions": 27, "properties": 24, "classes": 3, "variables": 1}),
    "mobu": ("MOBU-PYTHON-API-REF/", {"functions": 22, "variables": 26, "classes": 8}),
}
SOURCES = {
    "ue.inv": EPIC + "objects.inv?application_version=5.8",
    "blender45.inv": "https://docs.blender.org/api/4.5/objects.inv",
    "blender51.inv": "https://docs.blender.org/api/5.1/objects.inv",
    "godot.inv": "https://docs.godotengine.org/en/stable/objects.inv",
    "unity.json": "https://docs.unity3d.com/6000.0/Documentation/ScriptReference/docdata/index.json",
    "gimp.json": "https://developer.gimp.org/api/3.0/libgimp/index.json",
    "gimpui.json": "https://developer.gimp.org/api/3.0/libgimpui/index.json",
}
for cls in ("Node OpNode Geometry Prim Point Vertex Parm ParmTuple ParmTemplateGroup "
            "NetworkItem NetworkBox NodeType Matrix4 Vector3 SopNode ObjNode").split():
    SOURCES[f"hou_{cls}.html"] = f"https://www.sidefx.com/docs/houdini/hom/hou/{cls}.html"
for cls in "photoshop document documents layer layers action actionset selection solidcolor channel channels".split():
    SOURCES[f"ps_{cls}.html"] = "https://developer.adobe.com/photoshop/uxp/2022/ps-reference/classes/" + cls
for key, (suffix, sections) in DOXYGEN.items():
    for section, count in sections.items():
        for i in range(count):
            shard = f"{section}_{i:x}.js"
            SOURCES[f"{key}_{shard}"] = AUTODESK + suffix + "search/" + shard


def fetch(cache, key):
    destination = cache / key
    if destination.exists():
        return
    request = Request(SOURCES[key], headers={"User-Agent": "Mozilla/5.0 (compatible; TechConnector API Index)"})
    with urlopen(request, timeout=30) as response:
        data = response.read(32_000_001)
    if len(data) > 32_000_000:
        raise ValueError(key)
    destination.write_bytes(data)


def sphinx(key, data):
    header, _, version, _, body = data.split(b"\n", 4)
    if not header.startswith(b"# Sphinx inventory version 2"):
        raise ValueError(key)
    version = version.decode().split(": ")[1].strip()
    base = SOURCES[key].split("objects.inv")[0]
    stream = zlib.decompressobj()
    text = stream.decompress(body, 48_000_000)
    if not stream.eof:
        raise ValueError(key)
    lines = text.decode().splitlines()
    classes = {m[1]: m[2] for line in lines if (m := re.fullmatch(
        r"classes/class_(\S+) std:doc -?\d+ \S+ (\S+)", line))} if key == "godot.inv" else {}
    for line in lines:
        match = re.fullmatch(r"(\S+) (\S+) -?\d+ (\S+) .*", line)
        if not match:
            continue
        name, kind, link = match.groups()
        if not re.fullmatch(r"[\w@.%/#$+-]+", link) or ".." in link:
            continue
        url = base + link.removesuffix("$") + (name if link.endswith("$") else "")
        if key == "godot.inv":
            if kind == "std:label" and name.startswith("class_"):
                info = re.fullmatch(r"class_(.+?)_(method|property|signal)_(.+)", name)
                if info and info[1] in classes:
                    yield "godot", version, info[2], classes[info[1]] + "." + info[3], url
                else:
                    yield "godot", version, "class anchor", name, url
        elif kind.startswith("py:"):
            if key.startswith("blender") and link.startswith("bpy.types." + name.split(".")[0] + ".html"):
                name = "bpy.types." + name
            if key == "ue.inv":
                url = url.replace(".html", ".html?application_version=" + version, 1)
            yield "unreal" if key == "ue.inv" else "blender", version, kind[3:], name, url


def doxygen(key, data):
    short, section, _ = key.split("_")
    base = AUTODESK + DOXYGEN[short][0]
    for line in data.decode().splitlines():
        names = re.findall(r"\['(\w+)',(?=\[)", line)
        if len(names) < 2:
            continue
        for link, scope in re.findall(r"\['\.\./([\w.]+(?:#\w+)?)',\d+,'([^']+)'\]", line):
            if short == "max":
                symbol = scope.split("(")[0]
                if re.fullmatch(r"\w+(?:::\w+)+", symbol):
                    yield "3dsmax", "2026", "C++ SDK method", symbol, base + link
                continue
            scope = scope.replace("::", ".").split("(")[0]
            if not re.fullmatch(r"[\w.]+", scope):
                continue
            if short == "maya":
                if not scope.startswith("OpenMaya"):
                    continue
                host, scope = "maya", "maya.api." + scope
            else:
                if not scope.startswith("pyfbsdk"):
                    continue
                host = "motionbuilder"
            name = scope if scope.endswith("." + names[1]) else scope + "." + names[1]
            yield host, "2026", section, name, base + link


def records(key, data):
    if key.startswith("hou_"):
        cls = key[4:-5]
        for name in re.findall(r'class="[^"]*\bmethod item\b[^"]*"\s+id="(\w+)"', data.decode()):
            yield "houdini", "current", "method", f"hou.{cls}.{name}", SOURCES[key] + "#" + name
    elif key.startswith("ps_"):
        html = data.decode()
        owner = re.search(r'<h1[^>]*>([^<]+)</h1>', html)[1].replace(" ", "")
        for section in html.split('<h2 id="')[1:]:
            kind = section.split('"')[0].split("-")[0]
            if kind not in {"methods", "properties"}:
                continue
            for anchor, field in re.findall(r'<h3 id="([\w-]+)">(\w+)</h3>', section):
                yield "photoshop", "2022", kind, owner + "." + field, SOURCES[key] + "#" + anchor
            if kind == "properties":
                for field in re.findall(r'<div>\s*<div data-align="left">(\w+)</div>', section.split("<h3")[0]):
                    if field != "Name":
                        yield "photoshop", "2022", kind, owner + "." + field, SOURCES[key]
    elif key.endswith(".inv"):
        yield from sphinx(key, data)
    elif key.endswith(".js"):
        yield from doxygen(key, data)
    elif key == "unity.json":
        for slug, label in json.loads(data)["pages"]:
            if re.fullmatch(r"[\w.-]+", slug):
                yield "unity", "6000.0", "C# reference", label, SOURCES[key].split("docdata")[0] + slug + ".html"
    else:
        payload = json.loads(data)
        for item in payload["symbols"]:
            kind = item["type"]
            if kind not in {"method", "function", "ctor", "property", "signal", "class", "enum", "interface"}:
                continue
            name = ".".join(filter(None, [item.get("type_name"), item["name"]]))
            slug = {"function": "func"}.get(kind, kind)
            yield "gimp", "3.0", kind, payload["meta"]["ns"] + "." + name, SOURCES[key].rsplit("/", 1)[0] + f"/{slug}.{name}.html"


def build(cache, out=DOCS):
    baseline = json.loads((out / "official_api_name_index.json").read_text("utf8"))
    known = {(r["host"], r["version"], r["name"]) for r in baseline["entries"]}
    groups = {}
    for key in SOURCES:
        for host, version, kind, name, url in records(key, (cache / key).read_bytes()):
            if (host, version, name) in known or not name:
                continue
            groups.setdefault(host, set()).add((name, version, kind, url))
    manifest = {"sources": SOURCES, "hosts": {}}
    for host, rows in sorted(groups.items()):
        if not rows:
            raise ValueError(host)
        destination = out / f"api_members_{host}.json"
        text = "[\n" + ",\n".join(json.dumps(row, separators=(",", ":")) for row in sorted(rows)) + "\n]\n"
        destination.write_text(text, encoding="utf8", newline="\n")
        manifest["hosts"][host] = {"count": len(rows), "versions": sorted({r[1] for r in rows}),
                                   "families": dict(Counter(r[2] for r in sorted(rows)))}
    (out / "api_members_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    print({k: v["count"] for k, v in manifest["hosts"].items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cache", type=Path)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.download:
        args.cache.mkdir(parents=True, exist_ok=True)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda key: fetch(args.cache, key), SOURCES))
    build(args.cache)

