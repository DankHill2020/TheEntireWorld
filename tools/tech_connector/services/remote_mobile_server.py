"""HTTP mobile second-screen server for Tech Connector.

This intentionally exposes commands and state, not desktop button clicks. The
mobile page acts like a zoomable control surface backed by
ApplicationCommandService.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import html
from io import BytesIO
import json
from pathlib import Path
import secrets
import socket
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
from zipfile import ZIP_DEFLATED, ZipFile

from tech_connector.services.application_command_service import ApplicationCommandService
from tech_connector.services.qr_code_service import qr_svg


MOBILE_APP_DIR = Path(__file__).resolve().parent.parent / "mobile_app"
MOBILE_APK_DIR = Path(__file__).resolve().parent.parent / "mobile_apk"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".mp4": "video/mp4",
    ".ico": "image/x-icon",
    ".apk": "application/vnd.android.package-archive",
}


MOBILE_INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=5, user-scalable=yes">
  <title>Tech Connector Remote</title>
  <style>
    :root { color-scheme: dark; --bg:#020806; --panel:#06120e; --line:#00c875; --text:#ddffe9; --muted:#7dbb95; --warn:#ffb454; --bad:#ff6b6b; }
    * { box-sizing: border-box; }
    html, body { margin:0; min-height:100%; background:var(--bg); color:var(--text); font:14px/1.4 system-ui, -apple-system, Segoe UI, sans-serif; }
    body { overflow:hidden; touch-action:pan-x pan-y pinch-zoom; }
    button, textarea, input { font:inherit; color:var(--text); background:#010604; border:1px solid var(--line); border-radius:6px; }
    button { padding:8px 10px; font-weight:700; }
    textarea { width:100%; min-height:88px; resize:vertical; padding:10px; }
    .viewport { width:100vw; height:100vh; overflow:auto; touch-action:pan-x pan-y pinch-zoom; }
    .stage { transform-origin:0 0; min-width:980px; padding:14px; }
    header { display:flex; align-items:center; gap:10px; border-bottom:1px solid #075b36; padding-bottom:10px; position:sticky; top:0; background:rgba(2,8,6,.96); z-index:5; }
    h1 { font-size:18px; margin:0; color:#94ffc4; }
    .pill { border:1px solid #0c7a47; border-radius:999px; padding:4px 8px; color:var(--muted); }
    .grid { display:grid; grid-template-columns: 1.1fr .9fr; gap:12px; margin-top:12px; }
    .panel { border:1px solid #075b36; background:var(--panel); border-radius:8px; padding:12px; min-height:120px; }
    .panel h2 { margin:0 0 8px 0; color:#94ffc4; font-size:15px; }
    .toolbar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
    .muted { color:var(--muted); }
    .warn { color:var(--warn); }
    .bad { color:var(--bad); }
    .list { display:grid; gap:8px; max-height:42vh; overflow:auto; }
    .row { border:1px solid #064326; border-radius:6px; padding:8px; background:#020a07; }
    .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; white-space:pre-wrap; }
    #contextMenu { position:fixed; display:none; z-index:30; min-width:220px; background:#020a07; border:1px solid var(--line); border-radius:8px; padding:6px; box-shadow:0 12px 28px rgba(0,0,0,.45); }
    #contextMenu button { display:block; width:100%; text-align:left; margin:3px 0; border-color:#075b36; }
    @media (max-width: 800px) { .stage { min-width:760px; } .grid { grid-template-columns:1fr; } }
  </style>
</head>
<body>
  <div class="viewport" id="viewport">
    <main class="stage" id="stage">
      <header>
        <h1>Tech Connector Remote</h1>
        <span class="pill" id="online">Connecting</span>
        <span class="pill" id="project">Project</span>
        <span class="pill" id="model">Model</span>
        <div class="toolbar" style="margin-left:auto">
          <button onclick="zoomBy(.9)">-</button>
          <button onclick="zoomReset()">100%</button>
          <button onclick="zoomBy(1.1)">+</button>
          <button onclick="refreshAll()">Refresh</button>
        </div>
      </header>
      <section class="grid">
        <div class="panel" data-menu="prompt">
          <h2>Prompt View</h2>
          <textarea id="prompt" placeholder="Ask Tech Connector..."></textarea>
          <div class="toolbar" style="margin-top:8px">
            <button onclick="submitPrompt()">Send Prompt</button>
            <button onclick="command('continue_conversation', {})">Continue</button>
            <button onclick="command('request_screenshot', {})">Request Screenshot</button>
          </div>
          <p class="muted">Long-press any panel for 2 seconds to open actions. Pinch or use zoom controls to scale the whole screen.</p>
        </div>
        <div class="panel" data-menu="machine">
          <h2>Machine View</h2>
          <div id="status" class="mono muted">Loading...</div>
        </div>
        <div class="panel" data-menu="applications">
          <h2>Application View</h2>
          <div id="applications" class="list"></div>
        </div>
        <div class="panel" data-menu="jobs">
          <h2>Job View</h2>
          <div id="jobs" class="list"></div>
        </div>
        <div class="panel" data-menu="pipelines">
          <h2>Pipelines</h2>
          <div class="toolbar" style="margin-bottom:8px">
            <input id="pipelineFilter" placeholder="Filter pipelines..." oninput="refreshPipelines()" style="padding:8px; min-width:260px">
            <button onclick="refreshPipelines()">Refresh</button>
          </div>
          <div id="pipelines" class="list"></div>
        </div>
        <div class="panel" data-menu="events">
          <h2>Live Events</h2>
          <div id="events" class="list"></div>
        </div>
        <div class="panel" data-menu="image_editor" style="grid-column: 1 / -1;">
          <h2>❖ Mobile Image & Texture Editor</h2>
          <div class="toolbar" style="margin-bottom:8px">
            <button onclick="setMobileTool('brush')" id="btnToolBrush" style="border-color:#16f26a; background:#0c1c28; color:#16f26a">🖌 Brush</button>
            <button onclick="setMobileTool('eraser')" id="btnToolEraser">⌫ Eraser</button>
            <button onclick="setMobileTool('fill')" id="btnToolFill">⏍ Fill</button>
            <span class="muted">| Size:</span>
            <input type="range" id="mobileBrushSize" min="2" max="100" value="18" oninput="updateMobileBrush()" style="width:80px">
            <span class="muted">Opacity:</span>
            <input type="range" id="mobileBrushOpacity" min="1" max="100" value="100" oninput="updateMobileBrush()" style="width:80px">
            <input type="color" id="mobileBrushColor" value="#16f26a" onchange="updateMobileBrush()" style="width:34px; height:28px; padding:0; border:none; cursor:pointer">
          </div>
          <div class="toolbar" style="margin-bottom:8px">
            <span class="muted">🌫 Depth:</span>
            <button onclick="selectMobileAtmos(1)">1: Haze</button>
            <button onclick="selectMobileAtmos(2)">2: Mid</button>
            <button onclick="selectMobileAtmos(3)">3: Base</button>
            <button onclick="selectMobileAtmos(4)">4: Fore</button>
            <button onclick="selectMobileAtmos(5)">5: Peak</button>
            <span class="muted">| Actions:</span>
            <button onclick="mobileSendToDesktop()" style="background:linear-gradient(135deg, #1e9bff, #16f26a); color:#000; font-weight:bold">📲 Send Image to Desktop</button>
            <button onclick="mobilePushDcc()">⚡ Push to DCC</button>
            <button onclick="mobileCaptureDcc()">📸 Capture Viewport</button>
            <button onclick="clearMobileCanvas()">✕ Clear</button>
          </div>
          <div style="position:relative; width:100%; height:380px; background:#04080c; border:1px solid #12324a; border-radius:6px; overflow:hidden; touch-action:none">
            <canvas id="mobileCanvas" width="960" height="540" style="width:100%; height:100%; display:block; cursor:crosshair; touch-action:none"></canvas>
          </div>
        </div>
      </section>
    </main>
  </div>
  <nav id="contextMenu">
    <button onclick="hideMenu(); refreshAll()">Refresh Panel</button>
    <button onclick="hideMenu(); submitPrompt()">Send Prompt</button>
    <button onclick="hideMenu(); mobileSendToDesktop()">Send Image to Desktop</button>
    <button onclick="hideMenu(); command('request_screenshot', {})">Request Snapshot</button>
    <button onclick="hideMenu(); cancelLatest()">Cancel Latest Job</button>
    <button onclick="hideMenu(); zoomBy(1.15)">Zoom In</button>
    <button onclick="hideMenu(); zoomBy(.85)">Zoom Out</button>
  </nav>
  <script>
    const token = new URL(location.href).searchParams.get('token') || '';
    let scale = Number(localStorage.aiStudioRemoteScale || 1);
    let latestJob = '';
    let pressTimer = null;
    const stage = document.getElementById('stage');
    const menu = document.getElementById('contextMenu');

    // Mobile Image Editor State
    let mobileTool = 'brush';
    let mobileSize = 18;
    let mobileOpacity = 1.0;
    let mobileColor = '#16f26a';
    let isDrawing = false;
    let lastX = 0, lastY = 0;
    const canvas = document.getElementById('mobileCanvas');
    const ctx = canvas ? canvas.getContext('2d') : null;

    if (ctx) {
      ctx.fillStyle = '#181c24';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }

    function updateMobileBrush(){
      mobileSize = Number(document.getElementById('mobileBrushSize').value);
      mobileOpacity = Number(document.getElementById('mobileBrushOpacity').value) / 100;
      mobileColor = document.getElementById('mobileBrushColor').value;
    }

    function setMobileTool(tool){
      mobileTool = tool;
      ['Brush','Eraser','Fill'].forEach(t => {
        const el = document.getElementById('btnTool' + t);
        if (el) el.style.borderColor = (t.toLowerCase() === tool) ? '#16f26a' : '#075b36';
      });
    }

    function getCanvasPos(e){
      const rect = canvas.getBoundingClientRect();
      const clientX = (e.touches && e.touches.length > 0) ? e.touches[0].clientX : e.clientX;
      const clientY = (e.touches && e.touches.length > 0) ? e.touches[0].clientY : e.clientY;
      return {
        x: (clientX - rect.left) * (canvas.width / rect.width),
        y: (clientY - rect.top) * (canvas.height / rect.height)
      };
    }

    function startDraw(e){
      e.preventDefault();
      isDrawing = true;
      const pos = getCanvasPos(e);
      lastX = pos.x; lastY = pos.y;
      if (mobileTool === 'fill') {
        ctx.fillStyle = mobileColor;
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        isDrawing = false;
      }
    }

    function moveDraw(e){
      if (!isDrawing || !ctx) return;
      e.preventDefault();
      const pos = getCanvasPos(e);
      ctx.save();
      ctx.globalAlpha = mobileOpacity;
      ctx.lineWidth = mobileSize;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (mobileTool === 'eraser') {
        ctx.strokeStyle = '#181c24';
      } else {
        ctx.strokeStyle = mobileColor;
      }
      ctx.beginPath();
      ctx.moveTo(lastX, lastY);
      ctx.lineTo(pos.x, pos.y);
      ctx.stroke();
      ctx.restore();
      lastX = pos.x; lastY = pos.y;
    }

    function stopDraw(e){ isDrawing = false; }

    if (canvas) {
      canvas.addEventListener('mousedown', startDraw);
      canvas.addEventListener('mousemove', moveDraw);
      canvas.addEventListener('mouseup', stopDraw);
      canvas.addEventListener('touchstart', startDraw, {passive:false});
      canvas.addEventListener('touchmove', moveDraw, {passive:false});
      canvas.addEventListener('touchend', stopDraw);
    }

    function clearMobileCanvas(){
      if (!ctx) return;
      ctx.fillStyle = '#181c24';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }

    async function mobileSendToDesktop(){
      if (!canvas) return;
      const dataUrl = canvas.toDataURL('image/png');
      const res = await command('send_mobile_image_to_desktop', {image_data: dataUrl});
      if (res && res.ok) {
        alert('📲 Mobile drawing sent and opened in Desktop Tech Connector Image Editor!');
      } else {
        alert('Error sending to desktop: ' + (res.error || 'Unknown'));
      }
    }

    async function mobilePushDcc(){
      if (!canvas) return;
      const dataUrl = canvas.toDataURL('image/png');
      const res = await command('push_texture_to_dcc', {image_data: dataUrl, target: 'active_dcc'});
      if (res && res.ok) {
        alert('⚡ Mobile texture pushed to active DCC viewport!');
      } else {
        alert('Error pushing to DCC: ' + (res.error || 'Unknown'));
      }
    }

    async function mobileCaptureDcc(){
      const res = await command('capture_dcc_viewport', {dcc: 'Autodesk Maya'});
      if (res && res.image_data && ctx) {
        const img = new Image();
        img.onload = () => ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        img.src = res.image_data;
      } else if (res && res.error) {
        alert('Capture notice: ' + res.error);
      }
    }

    function selectMobileAtmos(level){
      document.getElementById('mobileBrushOpacity').value = Math.max(20, Math.min(100, 100 - (3 - level) * 20));
      updateMobileBrush();
    }

    function applyZoom(){ stage.style.transform = `scale(${scale})`; stage.style.width = `${100 / scale}%`; localStorage.aiStudioRemoteScale = scale; }
    function zoomBy(v){ scale = Math.max(.45, Math.min(2.8, scale * v)); applyZoom(); }
    function zoomReset(){ scale = 1; applyZoom(); }
    async function api(path, options={}){
      const headers = Object.assign({'X-AI-Studio-Token': token}, options.headers || {});
      if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
      const res = await fetch(path, Object.assign({}, options, {headers}));
      if (!res.ok) throw new Error(await res.text());
      return await res.json();
    }
    async function command(name, payload){
      const data = await api('/api/command', {method:'POST', body:JSON.stringify({command:name, payload:payload||{}})});
      await refreshAll();
      return data;
    }
    async function submitPrompt(){
      const prompt = document.getElementById('prompt').value.trim();
      if (!prompt) return;
      await command('submit_prompt', {prompt});
      document.getElementById('prompt').value = '';
    }
    async function cancelLatest(){ if (latestJob) await command('cancel_job', {job_id: latestJob}); }
    async function refreshPipelines(){
      const query = document.getElementById('pipelineFilter')?.value || '';
      const data = await api('/api/pipelines?query=' + encodeURIComponent(query));
      window.pipelineCache = data.pipelines || [];
      document.getElementById('pipelines').innerHTML = window.pipelineCache.map((p, i) => `<div class="row"><b>[${p.host}] ${p.name}</b><div>${p.goal || ''}</div><div class="muted">${p.slot_count} slots • ${p.capability_count} capabilities</div><div class="toolbar" style="margin-top:6px"><button onclick="runPipeline(${i})">Run</button><button onclick="openPipeline(${i})">Open on Desktop</button></div></div>`).join('') || '<div class="muted">No saved pipelines</div>';
    }
    async function runPipeline(index){ const p = (window.pipelineCache || [])[index]; if (p) await command('execute_workflow', {pipeline_id:p.id}); }
    async function openPipeline(index){ const p = (window.pipelineCache || [])[index]; if (p) await command('continue_conversation', {prompt:`Open pipeline ${p.name} on desktop`, pipeline_id:p.id}); }
    async function refreshApplications(){
      const data = await api('/api/applications');
      window.applicationCache = data.applications || [];
      document.getElementById('applications').innerHTML = window.applicationCache.map((app, i) => `<div class="row"><b>${app.name}</b> <span class="pill">${app.connected ? 'LIVE' : 'SETUP'}</span><div class="muted">${app.mode}</div><div>${(app.capabilities||[]).join(', ')}</div><div class="toolbar" style="margin-top:6px"><button onclick="monitorApplication(${i})">Monitor</button><button onclick="snapshotApplication(${i})">Snapshot</button></div><div class="muted">${app.monitoring_note || ''}</div></div>`).join('') || '<div class="muted">No application status available</div>';
    }
    async function monitorApplication(index){ const app = (window.applicationCache || [])[index]; if (app) await command('monitor_application', {application_id:app.id, view_mode:'status'}); }
    async function snapshotApplication(index){ const app = (window.applicationCache || [])[index]; if (app) await command('request_screenshot', {application_id:app.id, view_mode:'snapshot'}); }
    async function refreshAll(){
      try {
        const status = await api('/api/status');
        document.getElementById('online').textContent = status.status.studio_running ? 'Online' : 'Offline';
        document.getElementById('project').textContent = status.status.active_project || 'No project';
        document.getElementById('model').textContent = status.status.model || 'No model';
        document.getElementById('status').textContent = JSON.stringify(status.status, null, 2);
        await refreshApplications();
        const jobs = await api('/api/jobs');
        latestJob = jobs.jobs[0]?.job_id || latestJob;
        document.getElementById('jobs').innerHTML = jobs.jobs.map(j => `<div class="row"><b>${j.command}</b> <span class="pill">${j.status}</span><div>${j.current_step}</div><div class="muted">${j.progress}% • ${j.job_id}</div>${j.errors.length ? `<div class="bad">${j.errors.join('<br>')}</div>` : ''}${j.warnings.length ? `<div class="warn">${j.warnings.join('<br>')}</div>` : ''}</div>`).join('') || '<div class="muted">No jobs</div>';
        await refreshPipelines();
        const events = await api('/api/events?limit=40');
        document.getElementById('events').innerHTML = events.events.reverse().map(e => `<div class="row"><b>${e.event_type}</b> <span class="muted">${e.created_at}</span><div>${e.message}</div></div>`).join('') || '<div class="muted">No events</div>';
      } catch (err) {
        document.getElementById('online').textContent = 'Error';
        document.getElementById('status').textContent = String(err);
      }
    }
    function showMenu(x,y){ menu.style.left = x+'px'; menu.style.top = y+'px'; menu.style.display = 'block'; }
    function hideMenu(){ menu.style.display = 'none'; }
    document.addEventListener('pointerdown', e => { hideMenu(); pressTimer = setTimeout(() => showMenu(e.clientX, e.clientY), 2000); });
    document.addEventListener('pointerup', () => clearTimeout(pressTimer));
    document.addEventListener('pointercancel', () => clearTimeout(pressTimer));
    document.addEventListener('contextmenu', e => { e.preventDefault(); showMenu(e.clientX, e.clientY); });
    applyZoom(); refreshAll(); setInterval(refreshAll, 2500);
  </script>
</body>
</html>
"""


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"


class RemoteMobileServer:
    def __init__(
        self,
        command_service: ApplicationCommandService,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        token: str = "",
        mobile_apk_path: str | Path = "",
        public_mobile_apk_url: str = "",
    ):
        self.command_service = command_service
        self.host = host
        self.port = int(port)
        self.token = token or secrets.token_urlsafe(18)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._auth_lock = threading.RLock()
        self._pairing_code = ""
        self._pairing_code_expires_at = 0.0
        self._session_tokens: dict[str, float] = {}
        self.pairing_target_url = ""
        self._mobile_apk_path = Path(mobile_apk_path).resolve() if mobile_apk_path else None
        public_apk = urlparse(str(public_mobile_apk_url or "").strip())
        self._public_mobile_apk_url = (
            public_apk.geturl()
            if public_apk.scheme == "https"
            and public_apk.netloc
            and not public_apk.username
            and not public_apk.password
            else ""
        )

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def base_url(self) -> str:
        display_host = lan_ip() if self.host in {"0.0.0.0", ""} else self.host
        return f"http://{display_host}:{self.port}/"

    @property
    def pairing_url(self) -> str:
        display_host = lan_ip() if self.host in {"0.0.0.0", ""} else self.host
        return f"http://{display_host}:{self.port}/?pair={self._ensure_pairing_code()}"

    @property
    def pairing_qr_url(self) -> str:
        display_host = lan_ip() if self.host in {"0.0.0.0", ""} else self.host
        return f"http://{display_host}:{self.port}/pair?token={self.token}"

    @property
    def download_qr_url(self) -> str:
        if not self._public_mobile_apk_url and self.official_mobile_apk_path is None:
            return ""
        display_host = lan_ip() if self.host in {"0.0.0.0", ""} else self.host
        return f"http://{display_host}:{self.port}/download.svg?token={self.token}"

    @property
    def download_apk_url(self) -> str:
        if self._public_mobile_apk_url:
            return self._public_mobile_apk_url
        if self.official_mobile_apk_path is None:
            return ""
        display_host = lan_ip() if self.host in {"0.0.0.0", ""} else self.host
        return f"http://{display_host}:{self.port}/download/TechConnector-Mobile.apk?token={self.token}"

    @property
    def official_mobile_apk_path(self) -> Path | None:
        candidates = [self._mobile_apk_path] if self._mobile_apk_path else []
        candidates.append(MOBILE_APK_DIR / "TechConnector-Mobile.apk")
        for candidate in candidates:
            if candidate is not None and candidate.is_file():
                return candidate
        return None

    def start(self) -> str:
        if self._server is not None:
            return self.base_url
        handler_cls = self._handler_class()
        self._server = ThreadingHTTPServer((self.host, self.port), handler_cls)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.base_url

    def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        self._thread = None

    def _ensure_pairing_code(self) -> str:
        with self._auth_lock:
            if not self._pairing_code or time.time() >= self._pairing_code_expires_at:
                self._pairing_code = secrets.token_urlsafe(20)
                self._pairing_code_expires_at = time.time() + 300
            return self._pairing_code

    def exchange_pairing_code(self, code: str) -> dict[str, Any]:
        candidate = str(code or "").strip()
        with self._auth_lock:
            expected = self._pairing_code
            if (
                not candidate
                or not expected
                or time.time() >= self._pairing_code_expires_at
                or not secrets.compare_digest(candidate, expected)
            ):
                return {"ok": False, "error": "This pairing code is invalid or has expired."}
            # One scan creates one session. A fresh QR is required for another device.
            self._pairing_code = ""
            self._pairing_code_expires_at = 0.0
            session_token = secrets.token_urlsafe(32)
            self._session_tokens[session_token] = time.time() + (30 * 24 * 60 * 60)
        return {
            "ok": True,
            "token": session_token,
            "expires_in": 30 * 24 * 60 * 60,
            "workstation": socket.gethostname(),
        }

    def is_authorized_token(self, candidate: str) -> bool:
        value = str(candidate or "")
        if not value:
            return not self.token
        if self.token and secrets.compare_digest(value, self.token):
            return True
        now = time.time()
        with self._auth_lock:
            expired = [key for key, expiry in self._session_tokens.items() if expiry <= now]
            for key in expired:
                self._session_tokens.pop(key, None)
            return any(secrets.compare_digest(value, key) for key in self._session_tokens)

    def _handler_class(self):
        command_service = self.command_service
        token = self.token
        mobile_server = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "TechConnectorMobile/0.2"

            def log_message(self, _format: str, *_args: Any) -> None:
                return

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self._send_cors_headers()
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path == "/":
                    self._send_mobile_asset("index.html")
                    return
                if parsed.path in {"/app.css", "/app.js", "/manifest.webmanifest", "/sw.js", "/tech_connector_logo.png", "/tech_connector_logo.mp4", "/qr_code.svg", "/pairing_qr.svg"}:
                    self._send_mobile_asset(parsed.path.lstrip("/"))
                    return
                if parsed.path == "/pair":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    self._send_html(command_service_pairing_page())
                    return
                if parsed.path == "/pair.svg":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    self._send_svg(qr_svg(command_service_pairing_url()))
                    return
                if parsed.path == "/download.svg":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    self._send_svg(qr_svg(command_service_download_url()))
                    return
                if parsed.path == "/download/TechConnector-Mobile.apk":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    self._send_official_apk()
                    return
                if parsed.path == "/download/mobile-app.zip":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    self._send_mobile_zip()
                    return
                if parsed.path == "/api/discovery":
                    self._send_json({
                        "ok": True,
                        "service": "tech-connector",
                        "name": socket.gethostname(),
                        "pairing_required": True,
                        "version": "0.3",
                    })
                    return
                if not self._authorized(parsed):
                    self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                    return
                if parsed.path == "/api/status":
                    self._send_json(command_service.execute("retrieve_status"))
                    return
                if parsed.path == "/api/jobs":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("list_jobs", {"limit": query.get("limit", ["50"])[0], "state": query.get("state", ["all"])[0]}))
                    return
                if parsed.path == "/api/job":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("get_job", {"job_id": query.get("job_id", [""])[0]}))
                    return
                if parsed.path == "/api/pipelines":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("list_pipelines", {"query": query.get("query", [""])[0]}))
                    return
                if parsed.path == "/api/pipeline-graph":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("get_pipeline_graph", {"pipeline_id": query.get("pipeline_id", [""])[0]}))
                    return
                if parsed.path == "/api/node-catalog":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("list_node_catalog", {"query": query.get("query", [""])[0], "package": query.get("package", [""])[0]}))
                    return
                
                if parsed.path in {"/api/auth/slack/callback", "/api/auth/discord/callback", "/api/auth/atlassian/callback", "/api/auth/clickup/callback"}:
                    provider = parsed.path.split("/")[-2]
                    query = parse_qs(parsed.query)
                    code = query.get("code", [""])[0]
                    from tech_connector.services.connected_account_service import handle_oauth_callback
                    settings = getattr(command_service.app_service, "settings", {}) if hasattr(command_service, "app_service") and command_service.app_service else {}
                    ok, msg = handle_oauth_callback(provider, code, settings)
                    safe_provider = html.escape(provider.title())
                    safe_message = html.escape(str(msg or ""))
                    heading = "Connected" if ok else "Setup incomplete"
                    heading_color = "#16f26a" if ok else "#ffb454"
                    html_resp = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>{safe_provider} {heading}</title>
  <style>
    body {{ background: #080d14; color: #ecfff3; font-family: system-ui, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; text-align: center; }}
    .card {{ background: rgba(18, 50, 74, 0.6); padding: 40px; border-radius: 16px; border: 1px solid #16f26a; box-shadow: 0 0 30px rgba(22, 242, 106, 0.3); max-width: 480px; }}
    h1 {{ color: {heading_color}; margin-bottom: 12px; }}
    p {{ color: #8fd6a5; font-size: 15px; line-height: 1.5; }}
    .badge {{ display: inline-block; padding: 6px 16px; background: rgba(30, 155, 255, 0.2); border: 1px solid #1e9bff; border-radius: 20px; font-weight: bold; color: #ffffff; margin-top: 16px; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{safe_provider}: {heading}</h1>
    <p>{safe_message}</p>
    <div class="badge">You can close this window and return to Tech Connector.</div>
  </div>
</body>
</html>"""
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_resp.encode("utf-8"))
                    return

                if parsed.path == "/api/applications":
                    self._send_json(command_service.execute("list_applications"))
                    return
                if parsed.path == "/api/application-progress":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("application_progress", {"application_id": query.get("application_id", ["tech_connector"])[0]}))
                    return
                if parsed.path == "/api/screen.png":
                    data = command_service.screen_png_bytes(parse_qs(parsed.query).get("target", ["desktop"])[0])
                    if not data:
                        self._send_json({"ok": False, "error": "Screen capture unavailable"}, 503)
                        return
                    self._send_png(data)
                    return
                if parsed.path == "/api/events":
                    query = parse_qs(parsed.query)
                    self._send_json(command_service.execute("recent_events", {"limit": query.get("limit", ["100"])[0], "after_event_id": query.get("after_event_id", [""])[0]}))
                    return
                self._send_json({"ok": False, "error": "Not found"}, 404)

            
            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path == "/api/pairing/exchange":
                    result = mobile_server.exchange_pairing_code(self._read_json().get("pairing_code", ""))
                    self._send_json(result, 200 if result.get("ok") else 401)
                    return
                if parsed.path == "/api/slack/events":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    body = self._read_json()
                    if isinstance(body, dict) and body.get("type") == "url_verification":
                        self._send_json({"challenge": body.get("challenge")})
                        return
                    event = body.get("event") or {}
                    text = str(event.get("text") or "")
                    res = command_service.execute("handle_slack_inbound", {"text": text, "user_name": event.get("user")})
                    self._send_json(res)
                    return
                if parsed.path == "/api/slack/slash":
                    if not self._authorized(parsed):
                        self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                        return
                    length = int(self.headers.get("Content-Length", 0))
                    raw_data = self.rfile.read(length).decode("utf-8")
                    from urllib.parse import parse_qs
                    data = parse_qs(raw_data)
                    text = data.get("text", [""])[0]
                    user_name = data.get("user_name", ["slack_user"])[0]
                    channel_name = data.get("channel_name", ["general"])[0]
                    response_url = data.get("response_url", [""])[0]
                    res = command_service.execute("handle_slack_inbound", {
                        "text": text,
                        "user_name": user_name,
                        "channel_name": channel_name,
                        "response_url": response_url,
                    })
                    self._send_json({
                        "response_type": "in_channel",
                        "text": f"[Tech Connector] Processing prompt from @{user_name}: {text}",
                    })
                    return

                parsed = urlparse(self.path)
                if not self._authorized(parsed):
                    self._send_json({"ok": False, "error": "Unauthorized"}, 401)
                    return
                if parsed.path != "/api/command":
                    self._send_json({"ok": False, "error": "Not found"}, 404)
                    return
                payload = self._read_json()
                self._send_json(command_service.execute(str(payload.get("command") or ""), payload.get("payload") or {}))

            def _authorized(self, parsed) -> bool:
                if parsed.path in {"/api/auth/slack/callback", "/api/auth/discord/callback", "/api/auth/atlassian/callback", "/api/auth/clickup/callback"}:
                    return True

                if not token:
                    return True
                query_token = parse_qs(parsed.query).get("token", [""])[0]
                header_token = self.headers.get("X-AI-Studio-Token", "")
                return mobile_server.is_authorized_token(query_token or header_token)

            def _read_json(self) -> dict[str, Any]:
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                    data = json.loads(raw or "{}")
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def _send_html(self, text: str, status: int = 200) -> None:
                data = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_svg(self, text: str, status: int = 200) -> None:
                data = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_png(self, data: bytes, status: int = 200) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_mobile_asset(self, name: str) -> None:
                path = (MOBILE_APP_DIR / name).resolve()
                root = MOBILE_APP_DIR.resolve()
                if root not in path.parents and path != root:
                    self._send_json({"ok": False, "error": "Not found"}, 404)
                    return
                if not path.exists() or not path.is_file():
                    self._send_json({"ok": False, "error": "Not found"}, 404)
                    return
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", CONTENT_TYPES.get(path.suffix, "application/octet-stream"))
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_mobile_zip(self) -> None:
                buffer = BytesIO()
                with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
                    for path in MOBILE_APP_DIR.rglob("*"):
                        if path.is_file():
                            archive.write(path, path.relative_to(MOBILE_APP_DIR).as_posix())
                    archive.writestr(
                        "README.txt",
                        "Tech Connector Remote mobile client.\n\n"
                        "This is the thin second-screen client served by the desktop Tech Connector app. "
                        "For normal use, scan the QR code from Tech Connector so the token and workstation URL are filled in automatically.\n",
                    )
                data = buffer.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", 'attachment; filename="tech-connector-mobile-app.zip"')
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_official_apk(self) -> None:
                path = mobile_server.official_mobile_apk_path
                if path is None:
                    self._send_json({"ok": False, "error": "Official mobile APK is unavailable."}, 404)
                    return
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.android.package-archive")
                self.send_header("Content-Disposition", 'attachment; filename="TechConnector-Mobile.apk"')
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_json(self, data: dict[str, Any], status: int = 200) -> None:
                raw = json.dumps(data, ensure_ascii=True).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers()
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-AI-Studio-Token")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")

        def command_service_pairing_url() -> str:
            return self.pairing_target_url or self.pairing_url

        def command_service_pairing_page() -> str:
            target = command_service_pairing_url()
            safe_target = html.escape(target, quote=True)
            safe_token = html.escape(token, quote=True)
            workstation = html.escape(socket.gethostname())
            remote_pairing = target.startswith("https://") and (
                "relay_session=" in target or "/m.html#p=" in target
            )
            ready_label = "ANY-NETWORK PAIRING READY" if remote_pairing else "LOCAL PAIRING CODE READY"
            network_instruction = (
                f"Your phone and <strong>{workstation}</strong> may use different Wi-Fi or cellular connections."
                if remote_pairing else
                f"Keep the phone and <strong>{workstation}</strong> on the same Wi-Fi for local pairing."
            )
            return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Pair Tech Connector Mobile</title>
  <style>
    *{{box-sizing:border-box}} body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:28px;background:#070911;color:#f7f8ff;font:15px/1.5 system-ui,sans-serif}}
    .shell{{width:min(100%,560px)}} .brand{{display:flex;align-items:center;gap:10px;margin:0 0 16px;color:#aaa2ff;font-size:12px;font-weight:800;letter-spacing:.12em}}
    .mark{{width:12px;height:12px;border-radius:4px;background:#735fff;box-shadow:0 0 18px #735fff}}
    .card{{padding:28px;border:1px solid #292e42;border-radius:24px;background:linear-gradient(155deg,#151825,#0d0f18);box-shadow:0 28px 80px #0009;text-align:center}}
    .status{{display:inline-flex;align-items:center;gap:8px;padding:7px 11px;border:1px solid #2b594b;border-radius:999px;color:#79e5b7;background:#11241f;font-size:12px;font-weight:700}}
    .dot{{width:7px;height:7px;border-radius:50%;background:#53e5a4;box-shadow:0 0 10px #53e5a4}}
    h1{{margin:16px 0 6px;font-size:clamp(28px,6vw,40px);line-height:1.05;letter-spacing:-.04em}} .lede{{margin:0 auto 20px;max-width:38ch;color:#9ca4ba}}
    .qr{{display:block;width:min(100%,360px);aspect-ratio:1;margin:0 auto;padding:14px;border-radius:20px;background:#fff}}
    .steps{{display:grid;gap:8px;margin:20px 0 0;text-align:left;color:#c8cce0}} .step{{display:flex;gap:11px;align-items:flex-start;padding:11px 12px;border:1px solid #252a3a;border-radius:12px;background:#0b0d15}}
    .step b{{display:grid;place-items:center;flex:0 0 24px;height:24px;border-radius:8px;background:#5f4bd8;color:white;font-size:12px}}
    .meta{{display:flex;justify-content:space-between;gap:12px;margin-top:15px;color:#747d95;font-size:12px}} .timer{{color:#aaa2ff;font-variant-numeric:tabular-nums}}
    button{{width:100%;min-height:46px;margin-top:15px;border:1px solid #7869f5;border-radius:12px;background:#6652e7;color:#fff;font-weight:750;cursor:pointer}}
    #copied{{min-height:18px;margin:7px 0 0;color:#79e5b7;font-size:12px}}
  </style>
</head>
<body><main class="shell">
  <div class="brand"><span class="mark"></span>TECH CONNECTOR · MOBILE PAIRING</div>
  <section class="card">
    <div class="status"><span class="dot"></span>{ready_label}</div>
    <h1>Scan this pairing code</h1>
    <p class="lede">Open Tech Connector Mobile on your phone, tap <b>Scan workstation code</b>, and point it at this screen.</p>
    <img class="qr" src="/pair.svg?token={safe_token}" alt="One-time Tech Connector pairing QR code">
    <div class="steps"><div class="step"><b>1</b><span>{network_instruction}</span></div><div class="step"><b>2</b><span>This code works once and expires automatically.</span></div></div>
    <button id="copy" type="button">Copy pairing link</button><p id="copied" role="status"></p>
    <div class="meta"><span>One-time authenticated connection</span><span class="timer" id="timer">Expires in 5:00</span></div>
  </section>
</main>
<script>
  const target={json.dumps(target)}; let remaining=300;
  document.getElementById('copy').onclick=async()=>{{try{{await navigator.clipboard.writeText(target);document.getElementById('copied').textContent='Pairing link copied.'}}catch(_e){{document.getElementById('copied').textContent='Copy was blocked. Scan the QR instead.'}}}};
  setInterval(()=>{{remaining=Math.max(0,remaining-1);const m=Math.floor(remaining/60),s=String(remaining%60).padStart(2,'0');document.getElementById('timer').textContent=remaining?`Expires in ${{m}}:${{s}}`:'Expired — reopen Mobile Second Screen';}},1000);
</script></body></html>"""

        def command_service_download_url() -> str:
            return self.download_apk_url

        return Handler
