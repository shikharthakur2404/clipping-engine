"""Local zero-dependency Web Studio for clipping-engine (http://127.0.0.1:8787)."""

from __future__ import annotations

import json
import mimetypes
import threading
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from clipping_engine.compliance import audit_rendered_clip
from clipping_engine.hooks import build_fallback_candidates, rank_clip_candidates
from clipping_engine.ingest import ingest_source, probe_video
from clipping_engine.models import ClipCandidate, TranscriptSegment
from clipping_engine.overlays import has_pillow
from clipping_engine.render import has_subtitle_burn_support, has_videotoolbox, render_clip
from clipping_engine.scenes import detect_scene_cuts
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video

_STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="color-scheme" content="light dark" />
<title>Clipping Engine Studio — €0 Local M1</title>
<style>
:root {
  --bg-light: #f8fafc;
  --bg-dark: #0b1120;
  --surface-light: #ffffff;
  --surface-dark: #111827;
  --surface-2-light: #f1f5f9;
  --surface-2-dark: #1e293b;
  --text-light: #0f172a;
  --text-dark: #f1f5f9;
  --muted-light: #475569;
  --muted-dark: #94a3b8;
  --border-light: #cbd5e1;
  --border-dark: #334155;
  --accent-light: #0369a1;
  --accent-dark: #38bdf8;
  --accent-text-light: #ffffff;
  --accent-text-dark: #082f49;
  --ok-light: #166534;
  --ok-dark: #4ade80;
  --warn-light: #92400e;
  --warn-dark: #fbbf24;
  --bad-light: #991b1b;
  --bad-dark: #f87171;

  --bg: var(--bg-light);
  --surface: var(--surface-light);
  --surface-2: var(--surface-2-light);
  --text: var(--text-light);
  --muted: var(--muted-light);
  --border: var(--border-light);
  --accent: var(--accent-light);
  --accent-text: var(--accent-text-light);
  --ok: var(--ok-light);
  --warn: var(--warn-light);
  --bad: var(--bad-light);

  color-scheme: light dark;
  accent-color: var(--accent);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: var(--bg-dark);
    --surface: var(--surface-dark);
    --surface-2: var(--surface-2-dark);
    --text: var(--text-dark);
    --muted: var(--muted-dark);
    --border: var(--border-dark);
    --accent: var(--accent-dark);
    --accent-text: var(--accent-text-dark);
    --ok: var(--ok-dark);
    --warn: var(--warn-dark);
    --bad: var(--bad-dark);
  }
}
@supports (color: light-dark(white, black)) {
  :root {
    --bg: light-dark(var(--bg-light), var(--bg-dark));
    --surface: light-dark(var(--surface-light), var(--surface-dark));
    --surface-2: light-dark(var(--surface-2-light), var(--surface-2-dark));
    --text: light-dark(var(--text-light), var(--text-dark));
    --muted: light-dark(var(--muted-light), var(--muted-dark));
    --border: light-dark(var(--border-light), var(--border-dark));
    --accent: light-dark(var(--accent-light), var(--accent-dark));
    --accent-text: light-dark(var(--accent-text-light), var(--accent-text-dark));
    --ok: light-dark(var(--ok-light), var(--ok-dark));
    --warn: light-dark(var(--warn-light), var(--warn-dark));
    --bad: light-dark(var(--bad-light), var(--bad-dark));
    scrollbar-color: var(--muted) var(--surface-2);
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.45;
  padding: 20px;
}
main { max-width: 1120px; margin: 0 auto; display: grid; gap: 18px; }
header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  border-bottom: 2px solid var(--accent);
  padding-bottom: 12px;
}
h1 { margin: 0; font-size: 1.45rem; letter-spacing: -0.02em; }
h2 { margin: 0 0 10px 0; font-size: 1.1rem; }
.badge-row { display: flex; flex-wrap: wrap; gap: 8px; }
.badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.badge.ok { color: var(--ok); }
.badge.warn { color: var(--warn); }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 10px;
  align-items: end;
}
@media (max-width: 720px) { .form-grid { grid-template-columns: 1fr; } }
label { display: block; font-size: 0.85rem; font-weight: 600; margin-bottom: 4px; }
input[type="text"], input[type="number"], select {
  width: 100%;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 0.92rem;
}
.opts-row {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 12px;
  align-items: center;
}
.check-label { display: inline-flex; align-items: center; gap: 6px; font-weight: 500; margin: 0; }
button {
  cursor: pointer;
  border: 1px solid var(--accent);
  background: var(--accent);
  color: var(--accent-text);
  font-weight: 700;
  font-size: 0.9rem;
  padding: 9px 16px;
  border-radius: 8px;
}
button.secondary {
  background: var(--surface-2);
  color: var(--text);
  border-color: var(--border);
}
button:disabled { opacity: 0.55; cursor: not-allowed; }
.status-bar {
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-size: 0.88rem;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.table-wrapper {
  overflow: auto;
  max-inline-size: 100%;
  max-block-size: 520px;
  container-type: inline-size;
  border: 1px solid var(--border);
  border-radius: 8px;
}
@supports not (scrollbar-color: auto) {
  .table-wrapper { scrollbar-width: auto; }
  .table-wrapper::-webkit-scrollbar { width: 10px; height: 10px; }
  .table-wrapper::-webkit-scrollbar-thumb { background: var(--muted); }
  .table-wrapper::-webkit-scrollbar-track { background: var(--surface-2); }
}
table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 0.86rem; }
thead { position: sticky; inset-block-start: 0; z-index: 2; }
th, td {
  padding: 9px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}
thead th { background: var(--surface-2); font-weight: 700; }
tbody th { position: sticky; inset-inline-start: 0; background: var(--surface); font-weight: 700; z-index: 1; }
@container (width < 600px) {
  table, thead, tbody, tr, th, td { display: block; }
  thead { display: none; }
  tr { border-bottom: 2px solid var(--border); padding: 6px 0; }
  tbody th { position: static; background: var(--surface-2); }
  td[data-label]::before { content: attr(data-label) ": "; font-weight: 700; }
}
.video-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 14px;
}
.clip-card {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.clip-card video { width: 100%; aspect-ratio: 9/16; border-radius: 8px; background: #000; }
.small { font-size: 0.8rem; color: var(--muted); }
.chip-list { display: flex; flex-wrap: wrap; gap: 4px; }
.chip {
  font-size: 0.72rem;
  padding: 2px 6px;
  border-radius: 5px;
  background: var(--surface);
  border: 1px solid var(--border);
}
</style>
</head>
<body>
<main>
  <header>
    <div>
      <h1>&#9889; Clipping Engine Studio</h1>
      <div class="small">€0 Local M1 Pipeline · Select hooks &amp; auto-render 1080×1920 shorts</div>
    </div>
    <div id="env-badges" class="badge-row"></div>
  </header>

  <section class="card" aria-labelledby="ingest-heading">
    <h2 id="ingest-heading">1. Approved Source Video</h2>
    <div class="form-grid">
      <div>
        <label for="source-input">Approved YouTube URL or local MP4 path</label>
        <input id="source-input" type="text" placeholder="https://www.youtube.com/watch?v=... or /path/to/video.mp4" />
      </div>
      <button id="analyze-btn" type="button">Analyze &amp; Rank Hooks</button>
    </div>
    <div class="opts-row">
      <div>
        <label for="inbox-select">Or pick from inbox/</label>
        <select id="inbox-select"><option value="">-- select inbox file --</option></select>
      </div>
      <div>
        <label for="topn-input">Top N</label>
        <input id="topn-input" type="number" min="1" max="15" value="5" style="width:76px;" />
      </div>
      <div>
        <label for="layout-select">9:16 Layout</label>
        <select id="layout-select" style="width:140px;">
          <option value="blur">Blur Fit (Safe)</option>
          <option value="crop">Center Crop</option>
        </select>
      </div>
      <label class="check-label"><input id="opt-jumps" type="checkbox" checked /> Jump-cuts (cut dead air)</label>
      <label class="check-label"><input id="opt-caps" type="checkbox" checked /> Burn bold captions</label>
      <label class="check-label"><input id="opt-zoom" type="checkbox" /> 3s punch-zoom (crop)</label>
      <label class="check-label"><input id="opt-hw" type="checkbox" checked /> M1 VideoToolbox HW</label>
    </div>
    <div id="status-bar" class="status-bar" role="status" aria-live="polite">
      <span id="status-text">&#9679; Ready — paste an approved URL or choose an inbox file.</span>
      <span id="job-pill" class="small"></span>
    </div>
  </section>

  <section class="card" id="candidates-section" hidden aria-labelledby="cand-heading">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;">
      <h2 id="cand-heading" style="margin:0;">2. Pick Hooks &amp; Edit Banner Text</h2>
      <div style="display:flex;gap:8px;">
        <button id="select-all-btn" class="secondary" type="button">Toggle All</button>
        <button id="render-btn" type="button">Render Selected Shorts</button>
      </div>
    </div>
    <div tabindex="0" role="region" aria-labelledby="cand-caption" class="table-wrapper">
      <table>
        <caption id="cand-caption" class="small" style="text-align:left;padding:6px 10px;">Ranked hook candidates from local transcript &amp; scene telemetry</caption>
        <thead>
          <tr>
            <th>Pick</th>
            <th>Rank</th>
            <th>Window</th>
            <th>Score</th>
            <th>Opening Hook &amp; Editable Frame-1 Banner</th>
            <th>Signals</th>
          </tr>
        </thead>
        <tbody id="cand-tbody"></tbody>
      </table>
    </div>
  </section>

  <section class="card" id="renders-section" hidden aria-labelledby="renders-heading">
    <h2 id="renders-heading">3. Rendered Shorts &amp; Compliance Check</h2>
    <div id="video-grid" class="video-grid"></div>
  </section>
</main>
<script>
const $ = (id) => document.getElementById(id);
let currentSessionId = null;
let currentCandidates = [];
let pollTimer = null;

function esc(str) {
  const d = document.createElement("div");
  d.textContent = str == null ? "" : String(str);
  return d.innerHTML;
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

function setStatus(icon, text, pill = "") {
  $("status-text").textContent = icon + " " + text;
  $("job-pill").textContent = pill;
}

async function loadMeta() {
  const info = await api("/api/info");
  const badges = [
    ["VideoToolbox HW", info.videotoolbox],
    ["Pillow Burn-In", info.pillow],
    ["libass", info.libass],
    ["mlx-whisper", info.mlx_whisper],
    ["faster-whisper", info.faster_whisper],
  ];
  $("env-badges").innerHTML = badges.map(([label, ok]) =>
    `<span class="badge ${ok ? "ok" : "warn"}">${ok ? "&#10003;" : "&#9888;"} ${esc(label)}</span>`
  ).join("");

  const sel = $("inbox-select");
  sel.innerHTML = `<option value="">-- select inbox file (${info.inbox_files.length}) --</option>` +
    info.inbox_files.map((f) => `<option value="${esc(f.path)}">${esc(f.name)} (${f.size_mb} MB)</option>`).join("");
  if (info.latest_renders && info.latest_renders.length) {
    renderOutputCards(info.latest_renders);
  }
}

$("inbox-select").addEventListener("change", (e) => {
  if (e.target.value) $("source-input").value = e.target.value;
});

function renderCandidates(cands) {
  currentCandidates = cands;
  $("candidates-section").hidden = !cands.length;
  $("cand-tbody").innerHTML = cands.map((c, idx) => `
    <tr>
      <td data-label="Pick"><input type="checkbox" class="cand-pick" data-rank="${c.rank}" ${idx < 3 ? "checked" : ""} aria-label="Select clip ${c.rank}" /></td>
      <th scope="row">#${c.rank}</th>
      <td data-label="Window">${c.start.toFixed(1)}s–${c.end.toFixed(1)}s<br><span class="small">${c.duration.toFixed(1)}s</span></td>
      <td data-label="Score"><strong>${c.score.toFixed(1)}</strong></td>
      <td data-label="Hook">
        <div class="small" style="margin-bottom:4px;">${esc(c.hook_text || "(no transcript)")}</div>
        <input type="text" class="banner-input" data-rank="${c.rank}" value="${esc(c.suggested_title)}" aria-label="Banner text for clip ${c.rank}" />
      </td>
      <td data-label="Signals"><div class="chip-list">${(c.reasons || []).map((r) => `<span class="chip">${esc(r)}</span>`).join("")}</div></td>
    </tr>
  `).join("");
}

function renderOutputCards(items) {
  if (!items || !items.length) return;
  $("renders-section").hidden = false;
  $("video-grid").innerHTML = items.map((item) => {
    const ok = item.compliance ? item.compliance.passed : true;
    const checks = (item.compliance && item.compliance.checks || []).map((ck) =>
      `<span class="chip">${ck.ok ? "&#10003;" : "&#10007;"} ${esc(ck.name)}: ${esc(ck.detail)}</span>`
    ).join("");
    return `
      <article class="clip-card">
        <video controls preload="metadata" src="/api/video?path=${encodeURIComponent(item.video_path)}"></video>
        <div><strong>#${item.rank} ${esc(item.suggested_title)}</strong></div>
        <div class="small">${item.duration}s · ${ok ? "&#10003; Compliance PASS" : "&#9888; Check warnings"}</div>
        <div class="chip-list">${checks}</div>
        <div class="small" style="word-break:break-all;">${esc(item.video_path)}</div>
      </article>
    `;
  }).join("");
}

function pollJob(jobId, onDone) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const job = await api("/api/job/" + encodeURIComponent(jobId));
      setStatus(job.status === "error" ? "✕" : job.status === "done" ? "✓" : "⟳", job.message, job.status.toUpperCase());
      if (job.status === "done" || job.status === "error") {
        clearInterval(pollTimer);
        $("analyze-btn").disabled = false;
        $("render-btn").disabled = false;
        if (job.status === "done" && onDone) onDone(job.result);
      }
    } catch (err) {
      clearInterval(pollTimer);
      setStatus("✕", err.message, "ERROR");
      $("analyze-btn").disabled = false;
      $("render-btn").disabled = false;
    }
  }, 1000);
}

$("analyze-btn").addEventListener("click", async () => {
  const source = $("source-input").value.trim();
  if (!source) { setStatus("⚠", "Paste an approved URL or pick an inbox MP4 first."); return; }
  $("analyze-btn").disabled = true;
  setStatus("⟳", "Analyzing video, transcript & scene cuts...", "RUNNING");
  try {
    const res = await api("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source, top_n: Number($("topn-input").value) || 5 }),
    });
    currentSessionId = res.session_id;
    pollJob(res.job_id, (result) => renderCandidates(result.candidates || []));
  } catch (err) {
    $("analyze-btn").disabled = false;
    setStatus("✕", err.message, "ERROR");
  }
});

$("select-all-btn").addEventListener("click", () => {
  const boxes = [...document.querySelectorAll(".cand-pick")];
  const anyUnchecked = boxes.some((b) => !b.checked);
  boxes.forEach((b) => { b.checked = anyUnchecked; });
});

$("render-btn").addEventListener("click", async () => {
  const picks = [...document.querySelectorAll(".cand-pick:checked")].map((b) => Number(b.dataset.rank));
  if (!currentSessionId || !picks.length) { setStatus("⚠", "Select at least one hook candidate."); return; }
  const banners = {};
  document.querySelectorAll(".banner-input").forEach((el) => { banners[el.dataset.rank] = el.value; });
  $("render-btn").disabled = true;
  setStatus("⟳", `Rendering ${picks.length} short(s) on M1...`, "RENDERING");
  try {
    const res = await api("/api/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: currentSessionId,
        ranks: picks,
        banners,
        layout: $("layout-select").value,
        jump_cuts: $("opt-jumps").checked,
        burn_captions: $("opt-caps").checked,
        punch_zoom: $("opt-zoom").checked,
        prefer_hw: $("opt-hw").checked,
      }),
    });
    pollJob(res.job_id, (result) => renderOutputCards(result.rendered || []));
  } catch (err) {
    $("render-btn").disabled = false;
    setStatus("✕", err.message, "ERROR");
  }
});

loadMeta().catch((err) => setStatus("✕", err.message));
</script>
</body>
</html>
"""


class StudioState:
    """Thread-safe in-memory state for background analyze/render jobs."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.inbox_dir = self.root / "inbox"
        self.work_dir = self.root / "work"
        self.output_dir = self.root / "output"
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.sessions: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}

    def new_job(self, message: str) -> str:
        jid = uuid.uuid4().hex[:10]
        with self.lock:
            self.jobs[jid] = {"status": "running", "message": message, "result": None}
        return jid

    def update_job(self, jid: str, status: str, message: str, result: Any = None) -> None:
        with self.lock:
            self.jobs[jid] = {"status": status, "message": message, "result": result}

    def list_inbox(self) -> list[dict[str, Any]]:
        exts = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
        out = []
        for path in sorted(self.inbox_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in exts:
                out.append(
                    {
                        "name": path.name,
                        "path": str(path),
                        "size_mb": round(path.stat().st_size / (1024 * 1024), 1),
                    }
                )
        return out

    def latest_renders(self) -> list[dict[str, Any]]:
        kits = sorted(
            self.output_dir.glob("*/publish_kit.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not kits:
            return []
        try:
            payload = json.loads(kits[0].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return list(payload.get("rendered_clips", []))

    def is_allowed_video(self, target: Path) -> bool:
        try:
            resolved = target.resolve()
            resolved.relative_to(self.output_dir)
            return resolved.is_file()
        except ValueError:
            return False


def _make_handler(state: StudioState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                raw = _STUDIO_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/info":
                self._send_json(
                    200,
                    {
                        "videotoolbox": has_videotoolbox(),
                        "pillow": has_pillow(),
                        "libass": has_subtitle_burn_support(),
                        "mlx_whisper": has_mlx_whisper(),
                        "faster_whisper": has_faster_whisper(),
                        "inbox_dir": str(state.inbox_dir),
                        "inbox_files": state.list_inbox(),
                        "latest_renders": state.latest_renders(),
                    },
                )
                return

            if parsed.path.startswith("/api/job/"):
                jid = parsed.path.removeprefix("/api/job/")
                with state.lock:
                    job = state.jobs.get(jid)
                if job is None:
                    self._send_json(404, {"error": "Job not found"})
                    return
                self._send_json(200, job)
                return

            if parsed.path == "/api/video":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_path = qs.get("path", [""])[0]
                target = Path(raw_path)
                if not raw_path or not state.is_allowed_video(target):
                    self._send_json(403, {"error": "Forbidden video path"})
                    return
                data = target.read_bytes()
                mime = mimetypes.guess_type(target.name)[0] or "video/mp4"
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            try:
                body = self._read_json()
            except json.JSONDecodeError:
                self._send_json(400, {"error": "Invalid JSON body"})
                return

            if parsed.path == "/api/analyze":
                source = str(body.get("source", "")).strip()
                if not source:
                    self._send_json(400, {"error": "Source URL or file path required"})
                    return
                top_n = max(1, min(15, int(body.get("top_n", 5))))
                session_id = uuid.uuid4().hex[:10]
                job_id = state.new_job("Ingesting source video...")

                def _run_analyze() -> None:
                    try:
                        ingest = ingest_source(source, work_dir=state.work_dir)
                        meta = probe_video(ingest.video_path)
                        cache = state.work_dir / f"{ingest.slug}.transcript.json"
                        segments: list[TranscriptSegment] = []
                        if ingest.subtitle_path or has_mlx_whisper() or has_faster_whisper() or cache.is_file():
                            state.update_job(job_id, "running", "Extracting transcript & timestamps...")
                            segments = transcribe_video(
                                video_path=ingest.video_path,
                                subtitle_path=ingest.subtitle_path,
                                cache_path=cache,
                            )
                        state.update_job(job_id, "running", "Detecting scene cuts & ranking hooks...")
                        cuts = detect_scene_cuts(ingest.video_path)
                        candidates = (
                            rank_clip_candidates(segments, meta.duration, scene_cuts=cuts, top_n=top_n)
                            if segments
                            else build_fallback_candidates(meta.duration, top_n=top_n)
                        )
                        with state.lock:
                            state.sessions[session_id] = {
                                "ingest": ingest,
                                "meta": meta,
                                "segments": segments,
                                "candidates": candidates,
                            }
                        state.update_job(
                            job_id,
                            "done",
                            f"Found {len(candidates)} hook candidate(s). Pick and render.",
                            {"candidates": [c.to_dict() for c in candidates], "slug": ingest.slug},
                        )
                    except Exception as exc:
                        state.update_job(job_id, "error", str(exc))

                threading.Thread(target=_run_analyze, daemon=True).start()
                self._send_json(202, {"session_id": session_id, "job_id": job_id})
                return

            if parsed.path == "/api/render":
                session_id = str(body.get("session_id", ""))
                with state.lock:
                    sess = state.sessions.get(session_id)
                if sess is None:
                    self._send_json(404, {"error": "Session expired — analyze video again"})
                    return
                selected_ranks = {int(r) for r in body.get("ranks", [])}
                banners: dict[str, str] = dict(body.get("banners", {}))
                layout = "crop" if body.get("layout") == "crop" else "blur"
                jump_cuts = bool(body.get("jump_cuts", True))
                burn_captions = bool(body.get("burn_captions", True))
                punch_zoom = bool(body.get("punch_zoom", False))
                prefer_hw = bool(body.get("prefer_hw", True))
                picks: list[ClipCandidate] = [c for c in sess["candidates"] if c.rank in selected_ranks]
                if not picks:
                    self._send_json(400, {"error": "No matching candidates selected"})
                    return

                job_id = state.new_job(f"Rendering 0/{len(picks)} clips...")

                def _run_render() -> None:
                    try:
                        ingest = sess["ingest"]
                        meta = sess["meta"]
                        out_dir = state.output_dir / ingest.slug
                        rendered_items = []
                        for idx, cand in enumerate(picks, start=1):
                            state.update_job(job_id, "running", f"Rendering clip #{cand.rank} ({idx}/{len(picks)})...")
                            banner_text = banners.get(str(cand.rank), cand.suggested_title)
                            clip = render_clip(
                                source_video=ingest.video_path,
                                candidate=cand,
                                segments=sess["segments"],
                                output_dir=out_dir,
                                layout=layout,
                                burn_captions=burn_captions,
                                has_audio=meta.has_audio,
                                jump_cuts=jump_cuts,
                                hook_banner_text=banner_text,
                                punch_zoom=punch_zoom,
                                prefer_hw=prefer_hw,
                            )
                            item = clip.to_dict()
                            item["compliance"] = audit_rendered_clip(
                                Path(clip.video_path), require_audio=meta.has_audio
                            ).to_dict()
                            rendered_items.append(item)

                        kit = {
                            "source": str(ingest.video_path),
                            "slug": ingest.slug,
                            "layout": layout,
                            "rendered_clips": rendered_items,
                        }
                        (out_dir / "publish_kit.json").write_text(
                            json.dumps(kit, indent=2, ensure_ascii=False), encoding="utf-8"
                        )
                        state.update_job(
                            job_id,
                            "done",
                            f"Rendered {len(rendered_items)} short(s) -> {out_dir}",
                            {"rendered": rendered_items, "output_dir": str(out_dir)},
                        )
                    except Exception as exc:
                        state.update_job(job_id, "error", str(exc))

                threading.Thread(target=_run_render, daemon=True).start()
                self._send_json(202, {"job_id": job_id})
                return

            self._send_json(404, {"error": "Not found"})

    return Handler


def start_studio(root: Path, port: int = 8787, open_browser: bool = True) -> None:
    """Start local ThreadingHTTPServer bound strictly to 127.0.0.1."""
    state = StudioState(root)
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(state))
    url = f"http://127.0.0.1:{port}"
    print(f"Clipping Engine Studio running at {url}")
    print(f"Drop raw approved MP4s into: {state.inbox_dir}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStudio stopped.")
    finally:
        server.server_close()
