"""Publish the verified desktop UI guide as static, linked website pages.

Usage: python export_web_ui_guide.py <website-public-guide-directory>
The output directory should be dedicated to this guide. Vite copies files from
public/ into dist/ without changing their relative paths.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from markdown_it import MarkdownIt


DOCS = Path(__file__).resolve().parents[1] / "docs"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "api"
OFFICIAL_INDEX = DOCS / "official_api_name_index.json"
PAGES = (
    ("ui/README.md", "index.html", "Overview"),
    ("ui/GARDEN.md", "garden.html", "Garden UI and workflows"),
    ("ui/OPHANIM.md", "ophanim.html", "Ophanim UI and workflows"),
    ("UI_USER_GUIDE.md", "desktop.html", "Desktop guide"),
    ("CODE_INTELLIGENCE_GUIDE.md", "code-intelligence.html", "Function consolidation and docstrings"),
    ("MCP_USER_GUIDE.md", "mcp.html", "MCP and agent tools"),
    ("UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md", "unreal-mcp-autodetection.html", "Unreal MCP auto-detection"),
    ("ui/WORKSPACES.md", "workspaces.html", "Desktop workspaces"),
    ("ui/HOTKEYS.md", "hotkeys.html", "Keyboard shortcuts"),
    ("ui/TOOLING_REFERENCE.md", "tooling.html", "Menus and tooling"),
    ("ui/ASSETS.md", "assets.html", "Assets browser"),
    ("ui/DCC_WORKFLOWS.md", "dcc-workflows.html", "DCC workflows"),
    ("ui/ENGINE_EDITORS.md", "engine-editors.html", "Engine asset editors"),
    ("ui/ENGINE_ANIMATION.md", "engine-animation.html", "Animation and pose updates"),
    ("ui/CONVERSION.md", "conversion.html", "Engine conversion"),
    ("ui/MODULES_AND_LANGUAGES.md", "modules-and-languages.html", "Modules and languages"),
    ("ui/ADD_A_HOST.md", "add-a-host.html", "Add a host application"),
    ("CUSTOMIZATION_GUIDE.md", "customization.html", "Customize modules"),
    ("PROJECT_EDIT_CONVERGENCE.md", "project-edit-convergence.html", "Project edit workflow"),
    ("ui/API_REFERENCE.md", "api.html", "API reference"),
    ("NATIVE_DCC_API.md", "native-dcc-api.html", "Native host APIs"),
    ("ui/OPHANIM_TOOLS.md", "ophanim-tools.html", "Ophanim tools and automation"),
    ("INTEGRATIONS_API.md", "integrations.html", "Connected services"),
    ("HEADLESS_API.md", "headless-api.html", "Headless API"),
    ("REASONING_RUNTIME_API.md", "reasoning-api.html", "Reasoning API"),
    ("API_FUNCTION_CATALOG.md", "dcc-function-catalog.html", "DCC function catalog"),
    ("LLM_QUEUE_MANAGEMENT.md", "llm-queue.html", "LLM queue"),
    ("LICENSING_BACKEND_API.md", "licensing-api.html", "Licensing API contract"),
    ("LICENSING_ARCHITECTURE.md", "licensing-architecture.html", "Licensing architecture"),
    ("SOURCE_ACCESS_MODEL.md", "source-access.html", "Source access"),
    ("ENGINE_PARITY_PROGRAM.md", "engine-parity.html", "Engine parity"),
    ("TC_ENGINE_ASSET_SYSTEM_PLAN.md", "engine-assets.html", "Engine assets"),
    ("../examples/api/README.md", "api-examples.html", "API examples"),
    ("DIRECT_DCC_BRIDGE.md", "dcc-bridge.html", "DCC bridge"),
    ("BRIDGE_ARCHITECTURE.md", "bridge-architecture.html", "Bridge architecture"),
    ("HOST_MCP_INTEGRATION.md", "mcp-architecture.html", "MCP architecture"),
    ("PLUGIN_ARCHITECTURE.md", "plugin-architecture.html", "Plugin architecture"),
    ("MOBILE_REMOTE_RELAY.md", "mobile-relay.html", "Mobile second screen"),
    ("FEDERATED_DCC_VIEWPORT.md", "federated-viewport.html", "Federated viewport"),
    ("DCC_SMART_OPERATIONS.md", "dcc-operations.html", "DCC operations"),
    ("UNREAL_SMART_OPERATIONS.md", "unreal-operations.html", "Unreal operations"),
    ("MODEL_PROVIDERS.md", "models.html", "Model providers"),
)

NAV_GROUPS = (
    ("Start here", ("index.html", "garden.html", "ophanim.html", "desktop.html", "code-intelligence.html", "mcp.html", "unreal-mcp-autodetection.html", "workspaces.html", "hotkeys.html", "tooling.html", "assets.html", "ophanim-tools.html")),
    ("Configure and extend", ("modules-and-languages.html", "add-a-host.html", "customization.html", "project-edit-convergence.html")),
    ("API and catalogs", ("api.html", "native-dcc-api.html", "integrations.html", "headless-api.html", "reasoning-api.html", "dcc-function-catalog.html", "llm-queue.html", "licensing-api.html", "licensing-architecture.html", "source-access.html", "api-examples.html")),
    ("Engine", ("engine-editors.html", "engine-animation.html", "conversion.html", "engine-parity.html", "engine-assets.html")),
    ("Technical setup", ("dcc-bridge.html", "bridge-architecture.html", "mcp-architecture.html", "plugin-architecture.html", "mobile-relay.html", "federated-viewport.html", "dcc-operations.html", "unreal-operations.html", "models.html")),
)

SOURCE_INVENTORIES = (
    ("Engine", ("tech_connector/game_engine",), "source-engine.html"),
    ("3ds Max", ("max_tools",), "source-3dsmax.html"),
    ("Maya", ("maya_tools",), "source-maya.html"),
    ("Unreal", ("unreal_tools",), "source-unreal.html"),
    ("Blender", ("blender_tools",), "source-blender.html"),
    ("MotionBuilder", ("motionbuilder_tools", "mobu_tools"), "source-motionbuilder.html"),
    ("Substance Painter", ("substance_painter_tools",), "source-substance-painter.html"),
    ("Houdini", ("houdini_tools",), "source-houdini.html"),
    ("Unity", ("unity_tools",), "source-unity.html"),
    ("Photoshop bridge", ("tech_connector/bridges/photoshop",), "source-photoshop.html"),
)

CSS = """
:root{color-scheme:dark;--bg:#080f18;--panel:#102234;--line:#31516a;--ink:#e8f3fa;--muted:#a8c0cf;--accent:#63d4a1;--link:#80d8ff}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:2rem}
body{margin:0;background:radial-gradient(circle at 8% 0%,#193a43 0,#080f18 38%);color:var(--ink);font:16px/1.65 system-ui,'Segoe UI',sans-serif}
a{color:var(--link)}a:hover{color:#c4efff}a:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.site-header{position:sticky;top:0;z-index:100;background:#070d14;border-bottom:1px solid var(--line)}
.site-menu{display:flex;align-items:center;gap:4px;max-width:1180px;margin:0 auto;padding:9px 16px;overflow-x:auto;scrollbar-width:thin}
.site-menu a{flex:0 0 auto;padding:7px 11px;border-radius:6px;color:var(--accent);font-size:.84rem;font-weight:800;text-decoration:none;white-space:nowrap}
.site-menu a:hover,.site-menu a[aria-current=page]{background:#173b31;color:#fff}
.layout{display:grid;grid-template-columns:250px minmax(0,1fr);min-height:100vh}
.sidebar{position:sticky;top:51px;height:calc(100vh - 51px);overflow:auto;padding:24px 15px;background:#07131e;border-right:1px solid var(--line)}
.brand{display:block;color:#fff;font-weight:800;font-size:1.12rem;line-height:1.25;text-decoration:none;margin:4px 9px 24px}
.brand small{display:block;color:var(--accent);font-size:.72rem;letter-spacing:.13em;text-transform:uppercase;margin-bottom:7px}
.sidebar h2{color:var(--muted);font-size:.7rem;letter-spacing:.14em;text-transform:uppercase;margin:22px 9px 7px}
.sidebar nav a{display:block;padding:7px 10px;border-radius:7px;text-decoration:none;color:#cbdde9;font-size:.91rem}
.sidebar nav a:hover,.sidebar nav a[aria-current=page]{background:#17364a;color:#fff}
.nav-group{margin:.45rem 0;border:1px solid #294558;border-radius:9px;background:#0b1b28}.nav-group summary{padding:.65rem .7rem;color:var(--accent);font-size:.8rem;font-weight:800;letter-spacing:.04em;cursor:pointer;list-style-position:inside}.nav-group summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}.nav-group a{margin:0 .35rem .2rem}.nav-group[open]{padding-bottom:.4rem}
.back{display:block;margin:22px 9px;color:var(--accent);font-size:.9rem}
.main{min-width:0;max-width:1180px;width:100%;margin:0 auto;padding:38px clamp(20px,5vw,64px) 80px}
.eyebrow{color:var(--accent);font-size:.72rem;font-weight:800;letter-spacing:.16em;text-transform:uppercase}
.main article{background:rgba(12,27,41,.8);border:1px solid var(--line);border-radius:18px;padding:clamp(22px,4vw,46px);box-shadow:0 20px 55px #0005}
h1,h2,h3,h4{line-height:1.2;color:#fff}h1{font-size:clamp(2rem,4vw,3rem);margin-top:0}h2{font-size:1.55rem;margin-top:2.2rem;border-top:1px solid #294359;padding-top:1.4rem}h3{font-size:1.16rem;margin-top:1.6rem}
p,li{max-width:78ch}p{color:#d4e4ee}li{margin:.25rem 0}strong{color:#fff}blockquote{border-left:3px solid var(--accent);margin:1.5rem 0;padding:.2rem 1rem;background:#17332f}
img{display:block;max-width:100%;height:auto;margin:1.3rem 0 1.8rem;border:1px solid #47758b;border-radius:10px;box-shadow:0 12px 30px #0007}
code{background:#142e3b;color:#a7f0c7;padding:.1em .3em;border-radius:4px;overflow-wrap:anywhere}pre{background:#07121c;padding:1rem;overflow:auto;border-radius:8px;border:1px solid var(--line)}pre code{background:none;padding:0}
table{display:block;overflow-x:auto;border-collapse:collapse;max-width:100%;margin:1.5rem 0}th,td{border:1px solid #37536a;padding:.55rem .7rem;text-align:left;vertical-align:top}th{background:#17354a}tr:nth-child(even){background:#102738}
.mobile-top{display:none}.footer{color:var(--muted);font-size:.84rem;margin-top:25px}
.api-search{margin:1.3rem 0 2rem;padding:1.2rem;background:#0a1b29;border:1px solid var(--line);border-radius:12px}
.api-search label{display:block;font-weight:800;margin-bottom:.45rem}
.api-search-controls{display:flex;gap:.6rem;flex-wrap:wrap}.api-search input,.api-search select{min-height:46px;background:#06131e;color:var(--ink);border:1px solid #51718a;border-radius:8px;padding:.65rem .8rem;font:inherit}.api-search input{flex:1 1 260px}.api-search select{flex:0 1 190px}
.api-search-results{list-style:none;padding:0;margin:1rem 0 0;max-height:520px;overflow:auto}.api-search-results li{max-width:none;margin:0;border-top:1px solid #294359}.api-search-results a{display:block;padding:.7rem .3rem;text-decoration:none}.api-search-results a:hover,.api-search-results a:focus-visible{background:#17364a}.api-search-results small{display:block;color:var(--muted);line-height:1.4;overflow-wrap:anywhere}
.api-hosts{display:flex;gap:.6rem;flex-wrap:wrap;margin:1rem 0 2rem}.api-hosts a{display:inline-block;padding:.55rem .8rem;background:#153043;border:1px solid #3c6078;border-radius:8px;text-decoration:none}
.api-toc{columns:3 220px;column-gap:1.8rem;padding-left:1.2rem}.api-toc li{break-inside:avoid;overflow-wrap:anywhere}
.api-operation{border-top:1px solid #294359;padding:1.3rem 0;scroll-margin-top:1.5rem}.api-operation h2{border:0;padding:0;margin:0 0 .5rem;font-size:1.35rem;overflow-wrap:anywhere}.api-operation dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:.3rem .9rem}.api-operation dt{color:var(--muted)}.api-operation dd{margin:0;overflow-wrap:anywhere}.api-operation pre{white-space:pre-wrap;overflow-wrap:anywhere}.api-operation ul{margin:.4rem 0}
@media(max-width:780px){.site-menu{padding:8px 10px}.site-menu a{padding:6px 9px}.layout{display:block}.sidebar{position:static;height:auto;padding:12px 16px}.sidebar nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}.nav-group{min-width:0}.sidebar nav a{white-space:normal}.brand{margin:4px 0 10px}.back{margin:10px 0}.main{padding:20px 12px 60px}.main article{padding:20px}}
"""

SEARCH_WIDGET = '''<div class="api-search" data-api-search>
<label for="api-query">Search the API</label>
<div class="api-search-controls"><input id="api-query" type="search" placeholder="Function, host, argument, or topic" autocomplete="off" aria-controls="api-results"><select id="api-host" aria-label="Filter by host"><option value="">All references</option></select></div>
<p id="api-search-status" role="status" aria-live="polite">Type to search all API references.</p>
<ul id="api-results" class="api-search-results"></ul></div>'''

SEARCH_JS = '''(() => {
  const root = document.querySelector('[data-api-search]');
  if (!root) return;
  const query = root.querySelector('#api-query');
  const host = root.querySelector('#api-host');
  const status = root.querySelector('#api-search-status');
  const results = root.querySelector('#api-results');
  let entries = [];
  let coreLoaded = false;
  let nativeLoaded = false;
  let nativeLoading = false;
  let renderTimer;
  const normalized = value => String(value || '').toLocaleLowerCase();
  const groups = {
    '3ds max': ['3dsmax', '3ds Max'], '3dsmax': ['3dsmax', '3ds Max'],
    'blender': ['blender', 'Blender'], 'houdini': ['houdini', 'Houdini'],
    'maya': ['maya', 'Maya'], 'motionbuilder': ['motionbuilder', 'MotionBuilder'],
    'substance painter': ['substance_painter', 'Substance Painter'],
    'substance_painter': ['substance_painter', 'Substance Painter'],
    'unreal': ['unreal', 'Unreal'], 'unity': ['unity', 'Unity'],
    'gimp': ['gimp', 'GIMP'], 'photoshop': ['photoshop', 'Photoshop'],
    'photoshop bridge': ['photoshop', 'Photoshop'],
    'engine': ['engine', 'Garden'],
    'engine editor': ['engine', 'Garden'],
    'engine runtime': ['engine', 'Garden'],
    'kingdom': ['engine', 'Garden'],
    'garden': ['engine', 'Garden'], 'garden commands': ['engine', 'Garden'],
    'engine entry points': ['engine', 'Garden'], 'editor entry points': ['engine', 'Garden'],
    'configured runtime': ['engine', 'Garden'], 'scene viewer': ['engine', 'Garden'],
    'viewer commands': ['engine', 'Garden'], 'rigging commands': ['engine', 'Garden'],
    'godot': ['godot', 'Godot'], 'desktop': ['desktop', 'Desktop'],
    'ophanim': ['ophanim', 'Ophanim'], 'ophanim ui': ['ophanim', 'Ophanim'],
    'ophanim actions': ['ophanim', 'Ophanim']
  };
  for (const key of ['module', 'result', 'dcc caller', 'ai', 'core', 'dcc', 'dcc host', 'features', 'integrations', 'reasoning', 'ui']) {
    groups[key] = ['tech_connector', 'Tech Connector API'];
  }
  const groupFor = value => groups[normalized(value)] || [normalized(value), value];
  function render() {
    const terms = normalized(query.value).trim().split(/\\s+/).filter(Boolean);
    const selected = host.value;
    results.replaceChildren();
    if (!terms.length && !selected) { status.textContent = `Browse ${entries.length} references by host or type to search.`; return; }
    const matches = entries.filter(item => (!selected || groupFor(item.host)[0] === selected) && terms.every(term => item.search.includes(term)));
    const score = item => {
      const title = normalized(item.title), target = normalized(item.target);
      return terms.reduce((total, term) => total + (title === term ? 100 : title.startsWith(term) ? 60 : title.includes(term) ? 30 : target.includes(term) ? 15 : 1), 0);
    };
    matches.sort((left, right) => score(right) - score(left) || left.title.localeCompare(right.title));
    status.textContent = `${matches.length} matching reference${matches.length === 1 ? '' : 's'}${matches.length > 60 ? '; showing the first 60' : ''}${nativeLoading ? ' · loading official API names' : ''}.`;
    for (const item of matches.slice(0, 60)) {
      const li = document.createElement('li');
      const link = document.createElement('a');
      const local = /^([a-z0-9_-]+)\\.html(#.*)?$/i.exec(item.href);
      link.href = local && document.querySelector('base[href="/wp-content/dist/tech-connector-guide/"]')
        ? '/tech-connector-guide/' + (local[1] === 'index' ? '' : local[1].replaceAll('_', '-') + '/') + (local[2] || '')
        : item.href;
      link.textContent = item.title;
      if (new URL(link.href, location.href).origin !== location.origin) { link.target = '_blank'; link.rel = 'noopener noreferrer'; }
      const detail = document.createElement('small'); detail.textContent = `${groupFor(item.host)[1] || 'Guide'} · ${item.detail || ''}`;
      link.append(detail); li.append(link); results.append(li);
    }
  }
  const scheduleRender = () => { clearTimeout(renderTimer); renderTimer = setTimeout(render, 90); };
  function addHosts(data) {
    const previous = host.value;
    const choices = new Map([
      ...[...host.options].slice(1).map(option => [option.value, option.textContent]),
      ...data.map(item => groupFor(item.host)).filter(([key]) => key)
    ]);
    host.replaceChildren(host.options[0]);
    for (const [key, label] of [...choices].sort((left, right) => left[1].localeCompare(right[1]))) {
      const option = document.createElement('option'); option.value = key; option.textContent = label; host.append(option);
    }
    host.value = previous;
  }
  function loadNative() {
    if (!coreLoaded || nativeLoaded || nativeLoading) return;
    nativeLoading = true;
    render();
    fetch('official-api-search.json').then(response => { if (!response.ok) throw new Error('Official index unavailable'); return response.json(); }).then(data => {
      const found = data.items.map(([sourceIndex, name, path]) => {
        const source = data.sources[sourceIndex];
        return {host: source.host, title: `${name} · ${source.version}`, target: name,
          detail: `Official ${source.family} · ${source.version}; opens vendor documentation`,
          href: source.prefix + path + source.suffix};
      });
      found.push(...data.roots);
      entries.push(...found.map(item => ({...item, search: normalized([item.title, item.host, item.detail, item.target].join(' '))})));
      addHosts(found); nativeLoaded = true; nativeLoading = false; render();
    }).catch(() => { nativeLoading = false; status.textContent = 'Official API names are unavailable. Use the vendor reference links below.'; });
  }
  fetch('api-search.json').then(response => { if (!response.ok) throw new Error('Index unavailable'); return response.json(); }).then(data => {
    entries = data.map(item => ({...item, search: normalized([item.title, item.host, item.detail, item.target].join(' '))}));
    coreLoaded = true;
    addHosts(data);
    render();
    if (root.hasAttribute('data-native-search') || query.value.trim()) loadNative();
  }).catch(() => { status.textContent = 'Search is unavailable. Browse the host links below.'; });
  query.addEventListener('input', () => { scheduleRender(); if (query.value.trim()) loadNative(); });
  host.addEventListener('change', () => { scheduleRender(); if (host.value) loadNative(); });
  query.addEventListener('keydown', event => { if (event.key === 'Enter') { const first = results.querySelector('a'); if (first) { event.preventDefault(); first.click(); } } });
  document.addEventListener('keydown', event => { if (event.key === '/' && document.activeElement !== query && !['INPUT','TEXTAREA'].includes(document.activeElement?.tagName)) { event.preventDefault(); query.focus(); } });
})();'''

def _slug(value: str) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", "", value)).lower()
    value = re.sub(r"[^a-z0-9 _-]", "", value)
    return re.sub(r"[ _-]+", "-", value).strip("-")


def _render_markdown(source: Path, destinations: dict[Path, str]) -> str:
    markdown = source.read_text(encoding="utf-8")
    if source.name == "API_FUNCTION_CATALOG.md":
        # The generated catalog contains developer-machine source links. Keep
        # their visible file/line labels without publishing broken local URLs.
        markdown = re.sub(r"\[([^\]]+)\]\(C:/depot/tools/[^)]+\)", r"\1", markdown)
    # Internal engineering notes are outside the site. Keep their captions,
    # while still rejecting broken or accidentally omitted public guide links.
    if source.name == "HEADLESS_API.md":
        def internal_caption(match: re.Match[str]) -> str:
            target = (source.parent / urlsplit(match[2]).path).resolve()
            if target in destinations:
                return match[0]
            if not target.is_relative_to(DOCS.parents[1]) or not target.is_file():
                raise ValueError(f"Missing internal reference: {source}: {match[2]}")
            return match[1]

        markdown = re.sub(
            r"\[([^\]]+)\]\(((?:\.\./game_engine/|\.\./\.\./plugins/)[^)]*\.md(?:#[^)]*)?)\)",
            internal_caption, markdown,
        )
    content = MarkdownIt("commonmark", {"html": False}).enable("table").render(markdown)
    used_slugs: dict[str, int] = {}

    def heading(match: re.Match[str]) -> str:
        level, inner = match.group(1), match.group(2)
        base = _slug(inner) or "section"
        count = used_slugs.get(base, 0)
        used_slugs[base] = count + 1
        ident = base if count == 0 else f"{base}-{count}"
        return f'<h{level} id="{ident}">{inner}</h{level}>'

    content = re.sub(r"<h([1-6])>(.*?)</h\1>", heading, content, flags=re.S)

    def link(match: re.Match[str]) -> str:
        attr, raw = match.group(1), html.unescape(match.group(2))
        parts = urlsplit(raw)
        if parts.scheme or not parts.path:
            return match.group(0)
        target = (source.parent / parts.path).resolve()
        if attr == "src":
            if not target.is_relative_to(DOCS) or not target.is_file():
                raise ValueError(f"Missing guide image: {source}: {raw}")
            return f'{attr}="images/{html.escape(target.name, quote=True)}"'
        if target.suffix.lower() == ".md":
            if target not in destinations:
                raise ValueError(f"Unexported guide link: {source}: {raw}")
            href = destinations[target] + ("#" + parts.fragment if parts.fragment else "")
            return f'{attr}="{html.escape(href, quote=True)}"'
        if target.suffix.lower() == ".py" and target.is_relative_to(EXAMPLES.resolve()) and target.is_file():
            return f'{attr}="examples/{html.escape(target.name, quote=True)}"'
        return match.group(0)

    return re.sub(r'\b(href|src)="([^"]+)"', link, content)


def _function_id(entry_point: str) -> str:
    digest = hashlib.sha256(entry_point.encode("utf-8")).hexdigest()[:10]
    return f"fn-{_slug(entry_point)}-{digest}"


def _source_inventory(root: Path, packages: tuple[str, ...], label: str, page: str) -> tuple[str, list[dict]]:
    """Index source definitions without presenting private symbols as supported API."""
    modules: list[str] = []
    entries: list[dict] = []
    for package in packages:
        for path in sorted((root / package).rglob("*.py")) if (root / package).is_dir() else ():
            if "__pycache__" in path.parts:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"), filename=str(path))
            except SyntaxError:
                continue
            definitions = []
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    definitions.append((node, node.name, "module function"))
                elif isinstance(node, ast.ClassDef):
                    definitions.extend((member, f"{node.name}.{member.name}", "class method")
                                       for member in node.body if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)))
            if not definitions:
                continue
            module = path.relative_to(root).with_suffix("").as_posix().replace("/", ".")
            items = []
            for node, name, kind in definitions:
                target = f"{module}.{name}"
                ident = _function_id(target)
                visibility = "internal" if any(part.startswith("_") for part in name.split(".")) else "public name"
                signature = f"{'async ' if isinstance(node, ast.AsyncFunctionDef) else ''}def {name}({ast.unparse(node.args)})"
                if node.returns is not None:
                    signature += f" -> {ast.unparse(node.returns)}"
                summary = " ".join((ast.get_docstring(node) or "").split())[:240]
                source = f"{path.relative_to(root).as_posix()}:{node.lineno}"
                items.append(f'<section class="api-operation" id="{ident}"><h3>{html.escape(name)}</h3>'
                             f'<pre><code>{html.escape(signature)}</code></pre>'
                             f'<p>{html.escape(kind)} · {html.escape(visibility)} · <code>{html.escape(source)}</code></p>'
                             + (f'<p>{html.escape(summary)}</p>' if summary else '') + '</section>')
                entries.append({"host": label, "title": target, "target": target,
                                "detail": f"{kind} · {visibility} · {source} {summary}",
                                "href": f"{page}#{ident}"})
            modules.append(f'<section><h2>{html.escape(module)}</h2>{"".join(items)}</section>')
    host_note = ('<p><strong>Development-only:</strong> The Photoshop UXP bridge is disabled in production '
                 'until entitlement-derived pairing is available.</p>' if label == "Photoshop bridge" else '')
    body = (f'<h1>{html.escape(label)} source functions</h1><p>{len(entries)} definitions in the current source checkout. '
            'This source map includes internal helpers and class methods. It is not a supported API contract or a promise that a function can be called through a bridge. '
            'For supported entry points use the Python API reference or bundled DCC wrapper pages.</p>'
            + host_note + SEARCH_WIDGET + ''.join(modules))
    return body, entries


def _garden_command_reference() -> tuple[str, list[dict]]:
    from tech_connector.game_engine.integration.adaptive_scene_command_service import list_adaptive_scene_commands

    commands = list_adaptive_scene_commands()
    sections = []
    entries = []
    for item in commands:
        key = str(item["key"])
        ident = _function_id(key)
        subjects = ", ".join(item.get("subjects") or ())
        components = ", ".join(item.get("component_types") or ())
        gates = ", ".join(str(gate) for gate in item.get("missing_qualification_gates") or [])
        hosts = ", ".join(str(host) for host in item.get("preferred_hosts") or [])
        sections.append(f'<section class="api-operation" id="{ident}"><h2>{html.escape(str(item["label"]))}</h2>'
                        f'<p><code>{html.escape(key)}</code> · {html.escape(str(item["department"]))}</p>'
                        f'<p>{html.escape(str(item.get("notes") or ""))}</p>'
                        f'<p>Preferred hosts: {html.escape(hosts or "not specified")}. '
                        f'Native implementation: {html.escape(str(item.get("tc_native_status") or "unknown"))}.</p>'
                        + (f'<p>Subjects: {html.escape(subjects)}.</p>' if subjects else '')
                        + (f'<p>Components: {html.escape(components)}.</p>' if components else '')
                        + ('<p>Requires import into the engine.</p>' if item.get("engine_import_required") else '')
                        + (f'<p>Outstanding qualification: {html.escape(gates)}.</p>' if gates else '')
                        + '</section>')
        entries.append({"host": "Garden commands", "title": key, "target": key,
                        "detail": f'{item["label"]} · {item["department"]} · {item.get("notes") or ""}',
                        "href": f"garden-commands.html#{ident}"})
    body = (f'<h1>Garden scene commands</h1><p>{len(commands)} registered scene operations in the current build. '
            'Use <code>api.garden.search(query, department=...)</code> to find commands, '
            '<code>api.garden.describe(key)</code> to inspect target types and gates, and '
            '<code>api.garden.route(key, target)</code> '
            'to check a specific target. Registration and a native implementation do not prove a particular host route, asset edit, '
            'or platform qualification. Check each operation’s outstanding gates.</p>'
            + SEARCH_WIDGET + ''.join(sections))
    from tech_connector.game_engine.authoring.rigging_workspace_service import list_rigging_capabilities

    body += ('<h2 id="rigging">Rigging commands</h2><p>Use <code>from tech_connector import rigging_cmds</code>. '
             'Choose a controller with <code>controller = rigging_cmds.session(host)</code>. '
             'Check <code>rigging_cmds.capabilities(host)</code> for actual host availability.</p>')
    for row in list_rigging_capabilities():
        key = row["key"]
        ident = _function_id("rigging." + key)
        required = ", ".join(row["required_inputs"]) or "none"
        optional = ", ".join(row["optional_inputs"]) or "none"
        detail = f'Required inputs: {required}. Optional inputs: {optional}. Transfer: {row["engine_transfer"]}.'
        body += (f'<section class="api-operation" id="{ident}"><h3>{html.escape(row["label"])}</h3>'
                 f'<code>rigging_cmds.run(controller, "{html.escape(key)}", **payload)</code>'
                 f'<p>{html.escape(detail)}</p></section>')
        entries.append({"host": "rigging commands", "title": key, "target": row["label"],
                        "detail": detail, "href": f"garden-commands.html#{ident}"})
    return body, entries

def _host_links(catalog: dict, source_counts: dict[str, int], operation_counts: dict[str, int]) -> str:
    links = []
    for host, functions in sorted(catalog["hosts"].items()):
        source_count = source_counts.get(host, 0)
        display = "3ds Max" if host == "3dsmax" else host.replace("_", " ").title()
        label = f'{display} · {len(functions)} wrappers'
        if operation_counts.get(host):
            label += f' · {operation_counts[host]} registered operations'
        if source_count:
            label += f' · {source_count} source definitions'
        links.append(f'<a href="api-{html.escape(host)}.html">{html.escape(label)}</a>')
    return '<nav class="api-hosts" aria-label="DCC host references">' + "".join(links) + "</nav>"


def _host_reference(host: str, functions: list[dict], tools_root: Path, operations: dict) -> tuple[str, list[dict]]:
    contents = []
    toc = []
    entries = []
    for item in functions:
        point = str(item["entry_point"])
        ident = _function_id(point)
        call = str(item["api_call"])
        name = str(item["name"])
        signature = str(item.get("signature") or "")
        description = str(item.get("docstring") or "").strip()
        source = Path(str(item.get("file_path") or ""))
        source_label = source.relative_to(tools_root).as_posix() if source.is_relative_to(tools_root) else source.name
        source_label += f":{item.get('line') or 0}"
        toc.append(f'<li><a href="#{ident}">{html.escape(name)}</a></li>')
        args = []
        for param in item.get("params") or []:
            parameter = html.escape(str(param.get("name") or ""))
            annotation = html.escape(str(param.get("annotation") or ""))
            default = html.escape(str(param.get("default") or ""))
            detail = f" · {annotation}" if annotation else ""
            detail += f" · default {default}" if default else " · required"
            args.append(f"<li><code>{parameter}</code>{detail}</li>")
        related = []
        for item_related in item.get("related_functions") or []:
            related_point = str(item_related.get("entry_point") or "")
            if related_point:
                related.append(f'<li><a href="#{_function_id(related_point)}">{html.escape(str(item_related.get("api_call") or related_point))}</a></li>')
        contents.append(
            f'<section class="api-operation" id="{ident}"><h2>{html.escape(name)}</h2>'
            f'<pre><code>{html.escape(call)}</code></pre>'
            f'<dl><dt>Signature</dt><dd><code>{html.escape(signature)}</code></dd>'
            f'<dt>Target</dt><dd><code>{html.escape(point)}</code></dd>'
            f'<dt>Source</dt><dd><code>{html.escape(source_label)}</code></dd>'
            f'<dt>Name status</dt><dd>{"Use the full target path" if item.get("ambiguous_name") and not item.get("api_names") else "Friendly call available"}</dd></dl>'
            + (f'<p>{html.escape(description)}</p>' if description else '')
            + '<h3>Parameters</h3>' + (f'<ul>{"".join(args)}</ul>' if args else '<p>None documented.</p>')
            + (f'<h3>Related functions</h3><ul>{"".join(related)}</ul>' if related else '')
            + '</section>'
        )
        entries.append({
            "host": host,
            "title": call,
            "target": point,
            "detail": (signature + " " + " ".join(description.split())[:140]).strip(),
            "href": f"api-{host}.html#{ident}",
        })
    heading = html.escape("3ds Max" if host == "3dsmax" else host.replace("_", " ").title())
    operation_sections = []
    for key, operation in sorted(operations.items()):
        ident = _function_id(f"{host}.operation.{key}")
        mode = str(getattr(operation, "execution_mode", "host_native"))
        required = ", ".join(getattr(operation, "required", ()) or ()) or "none"
        optional = ", ".join(getattr(operation, "optional", ()) or ()) or "none"
        operation_sections.append(
            f'<section class="api-operation" id="{ident}"><h3>{html.escape(str(operation.label))}</h3>'
            f'<p><code>{html.escape(str(key))}</code> · {html.escape(mode)} · '
            f'{"changes project" if operation.mutates_project else "read-only or UI action"}</p>'
            f'<p>{html.escape(str(operation.description or "No description provided."))}</p>'
            f'<p>Required inputs: {html.escape(required)}. Optional inputs: {html.escape(optional)}.</p></section>'
        )
        entries.append({"host": host, "title": f"{host} · {key}", "target": str(operation.function),
                        "detail": f"Registered operation · {mode} · {operation.description}",
                        "href": f"api-{host}.html#{ident}"})
    from tech_connector.game_engine.integration.dcc_production_workflow_service import PRODUCTION_WORKFLOWS

    for workflow in PRODUCTION_WORKFLOWS.values():
        if workflow.host != host:
            continue
        ident = _function_id(f"workflow.{workflow.key}")
        steps = "".join(f'<li>{html.escape(step.label)} · <code>{html.escape(step.operation)}</code></li>'
                        for step in workflow.steps)
        operation_sections.append(
            f'<section id="{ident}"><h3>{html.escape(workflow.label)}</h3>'
            f'<p>Workflow key <code>{html.escape(workflow.key)}</code>. {html.escape(workflow.role)}.</p>'
            f'<ol>{steps}</ol></section>'
        )
        entries.append({"host": host, "title": workflow.key, "target": workflow.label,
                        "detail": "Production workflow · " + workflow.role, "href": f"api-{host}.html#{ident}"})
    status = ('<p><strong>Development-only:</strong> The Photoshop UXP bridge is disabled in production '
              'until entitlement-derived pairing is available. These registered operations are not a claim '
              'of a working production connection.</p>' if host == "photoshop" else '')
    operation_intro = ('<h2>Registered host operations</h2><p>These are planner and bridge operations, '
                       'not individual Python wrapper methods. Availability depends on a connected host, '
                       'its bridge, required inputs, and the operation’s execution mode.</p>'
                       + ''.join(operation_sections)) if operations else ''
    body = (f'<h1>{heading} API</h1><p>{len(functions)} bundled Tech Connector wrapper functions in the current source catalog. '
            'This is not a count of the host application’s native API. A listed function may require its host application and bridge to be available.</p>'
            + status + SEARCH_WIDGET + '<p><a href="dcc-function-catalog.html">← All hosts</a></p>'
            + (f'<h2>Bundled Python wrappers</h2><ol class="api-toc">{"".join(toc)}</ol>' if toc else '<p>No bundled Python wrappers are present for this host in the current checkout.</p>')
            + ''.join(contents) + operation_intro)
    return body, entries


def _public_functions(source: Path) -> dict:
    """Read module functions and explicit service re-exports without starting any hosts."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    functions = {}
    allowed = None
    for statement in tree.body:
        if (isinstance(statement, ast.Assign)
                and any(isinstance(key, ast.Name) and key.id == "__all__" for key in statement.targets)):
            allowed = set(ast.literal_eval(statement.value))
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not statement.name.startswith("_"):
                functions[statement.name] = (statement, source)
        elif isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Name):
            # A public alias such as reason = run_reasoning keeps its own call
            # spelling even though it shares the implementation and signature.
            original = functions.get(statement.value.id)
            if original:
                for target in statement.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        functions[target.id] = original
        elif (isinstance(statement, ast.ImportFrom) and statement.module
              and statement.module.startswith("tech_connector.services._api_")):
            module = source.parent / "services" / (statement.module.split(".")[-1] + ".py")
            targets = ast.parse(module.read_text(encoding="utf-8"), filename=str(module))
            definitions = {node.name: node for node in targets.body
                           if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for item in statement.names:
                name = item.asname or item.name
                if name.startswith("_"):
                    continue
                if item.name not in definitions:
                    raise ValueError(f"Unresolved API export {name} from {module.name}")
                functions[name] = (definitions[item.name], module)
    if allowed is not None:
        functions = {name: row for name, row in functions.items() if name in allowed}
    return functions


def _python_reference(tools_root: Path) -> tuple[str, list[dict]]:
    api_source = tools_root / "tech_connector" / "api.py"
    editor_source = tools_root / "tech_connector" / "game_engine" / "assets" / "editor_python_api.py"
    engine_source = tools_root / "tech_connector" / "game_engine" / "runtime" / "tc_engine_api.py"
    classes = {}
    for source in (api_source, editor_source, engine_source):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        classes.update({node.name: (node, source) for node in tree.body if isinstance(node, ast.ClassDef)})
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog

    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    local_methods = set(TCEditorAPI.capability_contract()["in_process_methods"])
    planner = dcc_operation_registry("tech_connector")
    transport = {entry.method: key for key, entry in native_editor_operation_catalog().items()}
    modules = {
        "module": api_source,
        "editor entry points": editor_source,
        "engine entry points": engine_source,
        "viewer commands": api_source.parent / "game_engine/integration/viewer_commands.py",
        "rigging commands": api_source.parent / "rigging_cmds.py",
    }
    namespaces = {
        "module": ("", "tc"),
        "core": ("TechConnectorHeadlessAPI", "api"),
        "result": ("APIResult", "result"),
        "dcc caller": ("DccFunctionCaller", "api.call_dcc_function"),
        "scene viewer": ("SceneViewerAPINamespace", "api.scene_viewer"),
        "viewer commands": ("", "tech_connector.viewer_cmds"),
        "rigging commands": ("", "tech_connector.rigging_cmds"),
        "editor entry points": ("", "tech_connector.game_engine.assets.editor_python_api"),
        "engine entry points": ("", "tech_connector.game_engine.runtime.tc_engine_api"),
        "configured runtime": ("ConfiguredRuntime", "configured_runtime"),
        "ai": ("AIAPINamespace", "api.ai"),
        "reasoning": ("ReasoningRuntimeNamespace", "api.reasoning"),
        "features": ("APIFeatureNamespace", "api.features"),
        "integrations": ("IntegrationsAPINamespace", "api.integrations"),
        "dcc": ("DccAPINamespace", "api.dcc"),
        "dcc host": ("DccHostAPINamespace", "api.dcc.<host>"),
        "kingdom": ("GameEngineAPINamespace", "api.kingdom"),
        "garden": ("UnifiedGardenAPINamespace", "api.garden"),
        "ophanim": ("ImageEditorAPINamespace", "api.ophanim"),
        "ui": ("UiAPINamespace", "api.ui"),
        "engine runtime": ("TCEngineAPI", "TCEngineAPI"),
        "engine editor": ("TCEditorAPI", "editor"),
    }
    # Match the public call surface. UI attachment hooks require Python objects
    # from the desktop process and cannot be invoked by API clients.
    excluded = {"attach_window", "attach_ui_window", "feature_handlers", "active_viewer_payload"}
    sections = []
    entries = []
    for namespace, (class_name, prefix) in namespaces.items():
        # UnifiedGardenAPINamespace.__getattr__ delegates editor first, then
        # viewport. Keep the compatibility namespace and stable old anchors.
        providers = [class_name] if class_name else []
        if namespace == "garden":
            providers.extend(("GameEngineAPINamespace", "SceneViewerAPINamespace"))
        methods = _public_functions(modules[namespace]) if namespace in modules else {}
        for provider in providers:
            class_node, source = classes[provider]
            for method in class_node.body:
                if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if method.name == "__call__" and provider == "DccFunctionCaller":
                    methods[""] = (method, source)
                    continue
                if method.name.startswith("_") or method.name in excluded:
                    continue
                if any(isinstance(item, ast.Name) and item.id == "property" for item in method.decorator_list):
                    continue
                methods.setdefault(method.name, (method, source))
        if not methods:
            continue
        heading = namespace.title()
        sections.append(f'<h2 id="namespace-{_slug(namespace)}">{heading}</h2>')
        if namespace == "module":
            sections.append(f'<p>{len(methods)} module functions. Call these using '
                            '<code>from tech_connector import api as tc</code>. '
                            'Use <code>api = tc.create_api(...)</code> for the client namespaces below.</p>')
        elif namespace in modules:
            sections.append(f'<p>{len(methods)} public functions in <code>{prefix}</code>.</p>')
        else:
            sections.append(f'<p>{len(methods)} public methods.</p>')
        if namespace == "garden":
            sections.append('<p>Garden combines editor and viewport methods. Use <code>api.garden.editor_capabilities()</code> '
                            'to check which editor methods can run through <code>editor_call</code>. '
                            '<a href="#namespace-engine-editor">Browse direct editor methods</a>. '
                            '<a href="garden-commands.html">Browse all registered scene commands</a>. '
                            'Use <code>api.garden.search()</code> and <code>api.garden.describe()</code> '
                            'to discover them; live execution requires an active viewer.</p>')
        elif namespace == "kingdom":
            sections.append('<p>This count covers the direct facade. The project editor declares additional '
                            'operations through <code>api.kingdom.editor_capabilities()</code>; inspect a '
                            'signature with <code>editor_describe()</code> and invoke a declared operation '
                            'with <code>editor_call()</code>.</p>')
        elif namespace == "ophanim":
            sections.append('<p>These methods cover opening and capture. '
                            '<a href="ophanim-tools.html">Browse the desktop image editor tools</a>; '
                            'those tools are not individual headless API methods.</p>')
        toc = []
        content = []
        for name, (method, source) in sorted(methods.items()):
            path = f"{prefix}.{name}" if name else prefix
            shortcuts = []
            if namespace == "engine editor":
                if name in transport:
                    shortcuts.append(transport[name])
                if f"editor.{name}" in planner:
                    shortcuts.append(f"editor.{name}")
            if namespace == "engine editor" and name in local_methods:
                shortcuts.append("Python only · returns raw bytes in this process")
            short_names = " · ".join(shortcuts)
            keys = f'<p>Registered keys <code>{html.escape(short_names)}</code></p>' if shortcuts else ""
            ident = _function_id(path)
            args = ast.unparse(method.args)
            if namespace not in modules:
                args = re.sub(r"^(?:self|cls)\b(?:,\s*)?", "", args)
            signature = f"{path}({args})"
            if method.returns:
                signature += f" -> {ast.unparse(method.returns)}"
            doc = (ast.get_docstring(method) or "").strip()
            toc.append(f'<li><a href="#{ident}">{html.escape(name or prefix)}</a></li>')
            content.append(f'<section class="api-operation" id="{ident}"><h2>{html.escape(path)}</h2>'
                           f'<pre><code>{html.escape(signature)}</code></pre>{keys}'
                           + (f'<p>{html.escape(doc)}</p>' if doc else '<p>No method description is available in the source.</p>')
                           + f'<p><small>Source: <code>{html.escape(source.relative_to(tools_root).as_posix())}:{method.lineno}</code></small></p></section>')
            entries.append({"host": namespace, "title": path, "target": path,
                            "detail": (signature + " " + short_names + " " + " ".join(doc.split())[:140]).strip(),
                            "href": f"python-api.html#{ident}"})
        sections.append(f'<ol class="api-toc">{"".join(toc)}</ol>' + ''.join(content))
    body = ('<h1>Python API methods</h1><p>Development reference. New features can precede the downloadable build. '
            'This page covers the Python module, client namespaces, engine runtime and asset editor. '
            'The aliases <code>api.game_engine</code>, <code>api.runtime</code> and <code>api.image_editor</code> '
            'share the Kingdom, Reasoning and Ophanim methods respectively. '
            'Use <code>api.surface()</code> in your installed build for the live signature inventory; access may depend on your license and configuration.</p>'
            '<p>Engine entries use <code>TCEngineAPI</code> from <code>tech_connector.game_engine.runtime.tc_engine_api</code> '
            'and <code>editor = TCEditorAPI(project_root)</code> from <code>tech_connector.game_engine.assets.editor_python_api</code>.</p>'
            + SEARCH_WIDGET + ''.join(sections))
    return body, entries


def _retain_catalog_links(body: str, host: str, entries: list[dict], previous: list[dict]) -> str:
    """Keep old wrapper bookmarks after source moves, without advertising retired calls."""
    page = f"api-{host}.html#"
    by_title: dict[str, list[str]] = {}
    anchors = set()
    for item in entries:
        anchor = item["href"].split("#")[-1]
        anchors.add(anchor)
        by_title.setdefault(item["title"], []).append(anchor)
    for item in previous:
        page_link = item.get("href", "")
        if item.get("host") != host or not page_link.startswith(page):
            continue
        old = page_link[len(page):]
        if old in anchors or not re.fullmatch(r"fn-[a-z0-9-]+", old):
            continue
        anchors.add(old)
        matches = by_title.get(item["title"], [])
        if len(matches) == 1:
            section = f'<section class="api-operation" id="{matches[0]}">'
            if section in body:
                body = body.replace(section, section + f'<span id="{old}"></span>', 1)
                continue
        body += (f'<p id="{old}">The previous entry for <code>{html.escape(item["title"])}</code> '
                 'has no unique match in the current build. Check the current operation list before calling it.</p>')
    return body


def _check_search_links(output: Path, index: list[dict]) -> None:
    """Reject broken deep links before an exported guide can replace a working one."""
    pages: dict[str, set[str]] = {}
    for item in index:
        page, _, target = item["href"].partition("#")
        if page not in pages:
            markup = (output / page).read_text(encoding="utf-8")
            ids = re.findall(r'\sid="([^"]+)"', markup)
            pages[page] = set(ids)
            if len(ids) != len(pages[page]):
                raise ValueError(f"Duplicate reference anchor on {page}")
        if target and target not in pages[page]:
            raise ValueError(f"Missing API reference anchor {page}#{target}")


def _website_page(page: str, filename: str) -> str:
    """Match the public guide's WordPress routes while keeping static search and images accessible."""
    root = "/tech-connector-guide/"
    route = root if filename == "index.html" else root + Path(filename).stem.replace("_", "-") + "/"

    def public_link(match: re.Match[str]) -> str:
        target = urlsplit(match[1])
        if target.scheme or target.netloc or target.path.startswith("/") or target.query:
            return match[0]
        if not target.path:
            path = route
        elif target.path == "../issues.html":
            path = "/mission/"
        elif target.path.startswith("../") and target.path.endswith(".html"):
            path = "/" if target.path == "../index.html" else f"/{Path(target.path).stem}/"
        elif target.path.endswith(".html"):
            path = root if target.path == "index.html" else root + Path(target.path).stem.replace("_", "-") + "/"
        else:
            return match[0]
        return 'href="' + path + ("#" + target.fragment if target.fragment else "") + '"'

    page = re.sub(r'href="([^"]+)"', public_link, page)
    page = page.replace('href="/mission/">Issues</a>', 'href="/mission/">Mission</a>')
    # WordPress injects the base and canonical metadata for each mapped page.
    return page


def export(output: Path, *, include_source_inventory: bool = False, prior_search: Path | None = None,
           website: bool = False) -> None:
    tools_root = Path(__file__).resolve().parents[2]
    if str(tools_root) not in sys.path:
        sys.path.insert(0, str(tools_root))
    from tech_connector.api import DCC_API_ALIASES, OPHANIM_EDITOR_ACTIONS
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from tech_connector.game_engine.integration.dcc_host_qualification_service import HOST_ROLE_PROFILES
    from tech_connector.services.api_catalog_service import discover_dcc_api_catalog

    catalog = discover_dcc_api_catalog(aliases=DCC_API_ALIASES)
    # Include operation-only integrations, without mutating the shared wrapper catalog.
    hosts = {host: [] for host in HOST_ROLE_PROFILES}
    # WordPress routes are provisioned separately. New operation-only hosts
    # must remain reachable without provisioning another page on the server.
    inline_hosts = (set(hosts) | {"desktop"}) - set(catalog["hosts"]) if website else set()
    catalog = {**catalog, "hosts": {**hosts, "desktop": [], **catalog["hosts"]}}
    operations = {host: dcc_operation_registry(host) for host in catalog["hosts"]}
    operation_counts = {host: len(items) for host, items in operations.items()}
    official_snapshot = json.loads(OFFICIAL_INDEX.read_text(encoding="utf-8"))
    if official_snapshot.get("schema") != "tech_connector.official_api_name_index.v1":
        raise ValueError("Unsupported official API name index snapshot")
    official_entries = []
    source_specs = []
    source_lookup = {}
    for source_url in official_snapshot["sources"]:
        parts = urlsplit(source_url)
        path_prefix = parts.path.rsplit("/", 1)[0] + "/"
        source_specs.append({"prefix": f"{parts.scheme}://{parts.netloc}{path_prefix}",
                             "suffix": "?" + parts.query if parts.query else ""})
    compact_items = []
    compact_roots = []
    for item in official_snapshot["entries"]:
        name = str(item["name"])
        host = str(item["host"])
        version = str(item["version"])
        if version == "see vendor page":
            compact_roots.append({"host": host, "title": name, "target": name,
                                  "detail": f"{item.get('label') or item['family']}; opens vendor documentation",
                                  "href": str(item["url"])})
            continue
        source_key = (host, str(item["family"]), version)
        if source_key not in source_lookup:
            source_lookup[source_key] = len(source_lookup)
            spec = source_specs[source_lookup[source_key]]
            spec.update({"host": host, "family": str(item["family"]), "version": version})
        source_index = source_lookup[source_key]
        spec = source_specs[source_index]
        url = str(item["url"])
        if not url.startswith(spec["prefix"]):
            raise ValueError(f"Official API URL outside its source index: {url}")
        relative = url[len(spec["prefix"]):]
        if spec["suffix"] and relative.endswith(spec["suffix"]):
            relative = relative[:-len(spec["suffix"])]
        compact_items.append([source_index, name, relative])
    official_count = len(compact_items) + len(compact_roots)
    catalog_root = Path(catalog["tools_root"]).resolve()
    source_inventories = []
    source_counts = {}
    if include_source_inventory:
        for label, packages, target in SOURCE_INVENTORIES:
            source_body, source_entries = _source_inventory(tools_root, packages, label, target)
            source_inventories.append((label, target, source_body, source_entries))
            source_counts[target.removeprefix("source-").removesuffix(".html").replace("-", "_")] = len(source_entries)
    destinations = {(DOCS / source).resolve(): target for source, target, _ in PAGES}
    output.mkdir(parents=True, exist_ok=True)
    if not include_source_inventory:
        for _, _, target in SOURCE_INVENTORIES:
            (output / target).unlink(missing_ok=True)
        (output / "source-functions.html").unlink(missing_ok=True)
    images = output / "images"
    images.mkdir(exist_ok=True)
    for source in (DOCS / "assets" / "ui").glob("*.png"):
        shutil.copyfile(source, images / source.name)
    examples = output / "examples"
    examples.mkdir(exist_ok=True)
    for source in EXAMPLES.glob("*.py"):
        shutil.copyfile(source, examples / source.name)
    (output / "guide.css").write_text(CSS.strip() + "\n", encoding="utf-8")
    (output / "api-search.js").write_text(SEARCH_JS + "\n", encoding="utf-8")
    (output / "official-api-search.json").write_text(
        json.dumps({"sources": source_specs, "items": compact_items, "roots": compact_roots},
                   ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )

    def write_page(target_name: str, title: str, body: str, *, searchable: bool = False) -> None:
        nav = []
        pages_by_target = {other_target: other_title for _source, other_target, other_title in PAGES}
        catalog_page = target_name.startswith(("api-", "source-")) or target_name in {"python-api.html", "garden-commands.html"}
        for group_title, group_targets in NAV_GROUPS:
            active_group = target_name in group_targets or (group_title == "API and catalogs" and catalog_page)
            nav.append(f'<details class="nav-group"{" open" if active_group else ""}><summary>{html.escape(group_title)}</summary>')
            for other_target in group_targets:
                other_title = pages_by_target[other_target]
                current = ' aria-current="page"' if other_target == target_name or (other_target == "dcc-function-catalog.html" and catalog_page) else ""
                nav.append(f'<a href="{other_target}"{current}>{html.escape(other_title)}</a>')
                if other_target == "dcc-function-catalog.html":
                    extras = [("python-api.html", "Python API methods"), ("garden-commands.html", "Garden commands")]
                    if include_source_inventory:
                        extras.insert(1, ("source-functions.html", "Source function index"))
                    for extra_target, extra_title in extras:
                        extra_current = ' aria-current="page"' if extra_target == target_name or (extra_target == "source-functions.html" and target_name.startswith("source-")) else ""
                        nav.append(f'<a href="{extra_target}"{extra_current}>{html.escape(extra_title)}</a>')
            nav.append('</details>')
        script = '<script src="api-search.js" defer></script>' if searchable else ''
        page = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} | Tech Connector UI Guide</title>
<meta name="description" content="Real Tech Connector UI screenshots and practical guidance for {html.escape(title.lower())}.">
<link rel="stylesheet" href="guide.css">{script}</head><body>
<header class="site-header"><nav class="site-menu" aria-label="Main website navigation"><a href="../index.html">Home</a><a href="../about.html">About</a><a href="../projects.html">Projects</a><a href="../tools.html" aria-current="page">Tools</a><a href="../services.html">Services</a><a href="../issues.html">Mission</a><a href="../merch.html">Merch</a><a href="../contact.html">Contact</a><a href="../donate.html">Donate</a></nav></header>
<div class="layout"><aside class="sidebar"><a class="brand" href="../index.html" aria-label="Back to The Entire World home"><small>The Entire World</small>Tech Connector UI Guide</a>
<nav aria-label="Guide pages">{''.join(nav)}</nav><a class="back" href="../tools.html">← Back to Tech Connector</a><a class="back" href="../index.html">⌂ The Entire World home</a></aside>
<main class="main"><div class="eyebrow">Product documentation · Current desktop UI</div><article>{body}</article>
<p class="footer">Screenshots show actual Tech Connector widgets with sample labels. A screenshot or saved graph does not prove a live DCC run.</p>
<p class="footer">© 2026 The Entire World, LLC. Tech Connector software and original documentation. All rights reserved. Third-party names and marks belong to their respective owners. <a href="../license-selection.html">License options</a>.</p></main></div></body></html>'''
        if website:
            page = _website_page(page, target_name)
        (output / target_name).write_text(page, encoding="utf-8")
        print(output / target_name)

    prior = prior_search or output / "api-search.json"
    previous = json.loads(prior.read_text(encoding="utf-8")) if prior.is_file() else []
    ophanim_entries = []
    embedded_entries = []
    for source_name, target_name, title in PAGES:
        if target_name == "dcc-function-catalog.html":
            total = sum(len(items) for items in catalog["hosts"].values())
            body = (f'<h1>DCC function catalog</h1><p>Search {total} bundled Tech Connector wrapper functions, then open a direct reference for its signature, parameters, source, and related operations. '
                    'These counts do not include Maya, Unreal, or other hosts’ native APIs. Installed packages and connected hosts may differ.</p>'
                    + SEARCH_WIDGET + ('<p><a href="source-functions.html">Browse DCC source definitions</a></p>' if include_source_inventory else '') + '<h2>Browse by host</h2>' + _host_links(catalog, source_counts, operation_counts)
                    + '<p><strong>RealFlow:</strong> No bridge, bundled wrapper, or registered operation is present in this build. The catalog does not claim RealFlow support.</p>')
            for host in sorted(inline_hosts):
                page_name = f"api-{host}.html"
                body = body.replace(f'href="{page_name}"', f'href="#host-{host}"')
                section, records = _host_reference(host, [], catalog_root, operations[host])
                section = section.replace(SEARCH_WIDGET, "").replace("<h1>", "<h2>").replace("</h1>", "</h2>")
                body += f'<section id="host-{host}">{section}</section>'
                for record in records:
                    record["href"] = record["href"].replace(page_name, target_name)
                    embedded_entries.append(record)
            write_page(target_name, title, body, searchable=True)
            continue
        source = (DOCS / source_name).resolve()
        body = _render_markdown(source, destinations)
        if target_name == "native-dcc-api.html":
            counts = official_snapshot["counts"]
            summary = (f'<p>The searchable library currently links {official_count:,} official names '
                       f'from versioned vendor indexes and entry points. Maya commands: '
                       f'{counts.get("maya/commands/2026", 0):,} (2026), '
                       f'{counts.get("maya/commands/2022", 0):,} (2022); '
                       f'OpenMaya classes: {counts.get("maya/OpenMaya classes/2026", 0):,}; '
                       f'Unreal types: {counts.get("unreal/Python types/5.8", 0):,} (5.8), '
                       f'{counts.get("unreal/Python types/4.27", 0):,} (4.27); '
                       f'Blender types: {counts.get("blender/bpy classes/4.5", 0):,} and operators: '
                       f'{counts.get("blender/bpy operators/4.5", 0):,} (4.5); '
                       f'Substance Painter members: {counts.get("substance_painter/Python members/current", 0):,}; '
                       f'GIMP classes and functions: {counts.get("gimp/Gimp classes and functions/3.0", 0) + counts.get("gimp/GimpUi classes and functions/3.0", 0):,} (3.0); '
                       f'Houdini HOM symbols: {counts.get("houdini/HOM symbols/current", 0):,}; '
                       f'MotionBuilder classes: {counts.get("motionbuilder/Python classes/2026", 0):,}. '
                       'Names link to the vendor pages; they are not a guarantee that your installed host exposes them.</p>')
            body = body.replace("</h1>", "</h1>" + summary + SEARCH_WIDGET.replace('data-api-search>', 'data-api-search data-native-search>'), 1)
        if target_name == "ophanim-tools.html":
            def tag_tool(match: re.Match[str]) -> str:
                description = html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
                ident = _function_id("ophanim-ui:" + description)
                ophanim_entries.append({"host": "Ophanim UI", "title": description,
                                        "target": "Ophanim desktop editor", "detail": "Desktop UI tool; not a separate headless API method",
                                        "href": f"ophanim-tools.html#{ident}"})
                return f'<li id="{ident}">{match.group(1)}</li>'
            body = re.sub(r"<li>(.*?)</li>", tag_tool, body, flags=re.S)
            actions = []
            for name, category in sorted(OPHANIM_EDITOR_ACTIONS.items()):
                ident = _function_id("api.ophanim.invoke:" + name)
                actions.append(f'<li id="{ident}"><code>{html.escape(name)}</code> · {html.escape(category)}</li>')
                ophanim_entries.append({"host": "Ophanim actions", "title": name,
                                        "target": f'api.ophanim.invoke("{name}")',
                                        "detail": f"{category} · requires an open editor and desktop UI thread",
                                        "href": f"ophanim-tools.html#{ident}"})
            body += '<h2>Scriptable actions on an open editor</h2><p>Call these through <code>api.ophanim.invoke(action, ...)</code>. Some actions show dialogs or require an active layer or selection.</p><ol>' + ''.join(actions) + '</ol>'
        if target_name == "api.html":
            source_link = ' · <a href="source-functions.html">Browse engine and DCC source functions</a>' if include_source_inventory else ''
            body = body.replace("</h1>", "</h1>" + SEARCH_WIDGET + '<p>Choose the reference that matches your task: <a href="python-api.html">public Python methods</a> · <a href="dcc-function-catalog.html">bundled DCC wrappers and host counts</a> · <a href="native-dcc-api.html">native vendor API names</a> · <a href="garden-commands.html">Garden scene and rigging commands</a> · <a href="ophanim-tools.html">Ophanim actions</a>' + source_link + ' · <a href="integrations.html">connected services</a>.</p><p>Host counts live in the DCC catalog so this overview does not repeat a potentially stale copy. A reference name, source definition, and registered operation each describe a different level of availability.</p>', 1)
        write_page(target_name, title, body, searchable=target_name in {"api.html", "native-dcc-api.html"})

    index = [*ophanim_entries, *embedded_entries]
    for host, functions in sorted(catalog["hosts"].items()):
        if host in inline_hosts:
            continue
        body, entries = _host_reference(host, functions, catalog_root, operations[host])
        body = _retain_catalog_links(body, host, entries, previous)
        write_page(f"api-{host}.html", f"{host.replace('_', ' ').title()} API", body, searchable=True)
        index.extend(entries)
    python_body, python_entries = _python_reference(tools_root)
    write_page("python-api.html", "Python API methods", python_body, searchable=True)
    index.extend(python_entries)
    garden_body, garden_entries = _garden_command_reference()
    write_page("garden-commands.html", "Garden commands", garden_body, searchable=True)
    index.extend(garden_entries)
    if include_source_inventory:
        source_links = []
        for label, target, source_body, source_entries in source_inventories:
            write_page(target, f"{label} source functions", source_body, searchable=True)
            index.extend(source_entries)
            source_links.append(f'<li><a href="{target}">{html.escape(label)} · {len(source_entries)} definitions</a></li>')
        write_page("source-functions.html", "Source function index",
                   '<h1>Engine and DCC source function index</h1><p>Browse module functions and class methods in the current checkout, including internal helpers. '
                   'These are source definitions, not promises of stable API support or successful execution in a connected host. '
                   'Use the Python API reference for supported Tech Connector entry points and live native catalog discovery for installed host APIs.</p>'
                   + SEARCH_WIDGET + '<ul>' + ''.join(source_links) + '</ul>', searchable=True)
    for source_name, target_name, title in PAGES:
        if target_name == "dcc-function-catalog.html":
            continue
        page = (output / target_name).read_text(encoding="utf-8")
        for match in re.finditer(r'<h([1-3]) id="([^"]+)">(.*?)</h\1>', page, re.S):
            heading = html.unescape(re.sub(r"<[^>]+>", "", match.group(3))).strip()
            if heading:
                native_host = ("maya" if heading.startswith("maya.") else "unreal" if heading.startswith("unreal.") else "") if target_name == "native-dcc-api.html" else ""
                detail = title
                if native_host:
                    next_heading = re.search(r"<h[1-3](?:\s|>)", page[match.end():])
                    section_end = match.end() + next_heading.start() if next_heading else len(page)
                    detail = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page[match.end():section_end])).split())[:260]
                index.append({"host": native_host, "title": heading, "target": title,
                              "detail": ("Native host API · " + detail) if native_host else title,
                              "href": f"{target_name}#{match.group(2)}"})
    _check_search_links(output, index)
    (output / "api-search.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Indexed {len(index)} API and guide references")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--include-source-inventory", action="store_true",
                        help="Generate source definition pages for an explicitly approved public inventory.")
    parser.add_argument("--prior-search", type=Path, help="Previously published API search JSON for bookmark migration.")
    parser.add_argument("--website", action="store_true", help="Use public WordPress links instead of local file URLs.")
    args = parser.parse_args()
    export(args.output.resolve(), include_source_inventory=args.include_source_inventory, prior_search=args.prior_search, website=args.website)
