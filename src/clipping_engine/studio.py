"""Local zero-dependency Web Studio for clipping-engine (http://127.0.0.1:8787)."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from clipping_engine.board import SITE, Board
from clipping_engine.compliance import (
    audit_rendered_clip,
    clip_limits,
    find_campaign,
    post_caption,
)
from clipping_engine.feedback import load_hook_weights
from clipping_engine.hooks import select_clips
from clipping_engine.ingest import ingest_source, is_url, probe_video
from clipping_engine.models import ClipCandidate, TranscriptSegment
from clipping_engine.notify import Notifier
from clipping_engine.overlays import has_pillow, render_hook_banner_png
from clipping_engine.render import LAYOUTS, has_videotoolbox, render_clip
from clipping_engine.scenes import detect_scene_cuts
from clipping_engine.tracking import face_backend
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video

MAX_TRIM_SEC = 3.0
LOOKS = ("", "light", "dark", "night")
# Choices the Studio remembers, with their defaults. Saved on the computer, so a phone shares them.
SETTINGS: dict[str, Any] = {
    "look": "",
    "layout": "blur",
    "jump_cuts": True,
    "burn_captions": True,
    "opening_punch": False,
    "punch_zoom": False,
    "progress_bar": False,
    "vignette": False,
    "prefer_hw": True,
    "top_n": 5,
    "board_rate": "1",
    "board_platform": "",
    "board_sort": "room",
}
_PHONE_BIND = "0.0.0.0"  # every network interface, but only with a key

_STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="color-scheme" content="light dark" />
<title>Clipping Engine Studio</title>
<style>
/* Calm on purpose: soft contrast, muted colors, no pure white or black. Text stays above 4.5:1. */
:root {
  --bg-light: #eef0eb;
  --bg-dark: #1d2023;
  --surface-light: #f6f7f3;
  --surface-dark: #25292d;
  --surface-2-light: #e4e7df;
  --surface-2-dark: #2d3237;
  --text-light: #2b302d;
  --text-dark: #d6d5cf;
  --muted-light: #565e58;
  --muted-dark: #a3a59f;
  --border-light: #b9c0b4;
  --border-dark: #4a5258;
  --accent-light: #2f6b5f;
  --accent-dark: #8bb8ab;
  --accent-text-light: #f6f7f3;
  --accent-text-dark: #1b2421;
  --ok-light: #38663c;
  --ok-dark: #93bf92;
  --warn-light: #7a5018;
  --warn-dark: #d6ab72;
  --bad-light: #8f3f38;
  --bad-dark: #dc9a90;
  --mark-light: #e2c27a;
  --mark-dark: #cfae68;
  --mark-text-light: #2b2a22;
  --mark-text-dark: #25221a;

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
  --mark: var(--mark-light);
  --mark-text: var(--mark-text-light);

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
    --mark: var(--mark-dark);
    --mark-text: var(--mark-text-dark);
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
    --mark: light-dark(var(--mark-light), var(--mark-dark));
    --mark-text: light-dark(var(--mark-text-light), var(--mark-text-dark));
    scrollbar-color: var(--muted) var(--surface-2);
  }
}
@supports not (color: light-dark(white, black)) { .look { display: none !important; } }
:root[data-look="light"] { color-scheme: light; }
:root[data-look="dark"] { color-scheme: dark; }
:root[data-look="night"] {
  color-scheme: dark;
  --bg-dark: #1a1613;
  --surface-dark: #221d19;
  --surface-2-dark: #2b2520;
  --text-dark: #cdbfae;
  --muted-dark: #a09382;
  --border-dark: #4b4138;
  --accent-dark: #c79a63;
  --accent-text-dark: #231a10;
  --ok-dark: #a3ad7c;
  --warn-dark: #d19a5b;
  --bad-dark: #d08f7d;
  --mark-dark: #b98f52;
  --mark-text-dark: #1f180e;
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
html { scroll-padding-top: 130px; } /* keeps jumps and keyboard focus clear of the sticky guide */
body {
  margin: 0;
  font: 1rem/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
}
main, header { max-width: 1040px; margin: 0 auto; padding: 0 16px; }
header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px 16px;
  padding-block: 12px;
}
h1 { margin: 0; font-size: 1.15rem; letter-spacing: -0.01em; }
h2 { margin: 0 0 16px; font-size: 1.6rem; line-height: 1.2; letter-spacing: -0.02em; }
h3 { margin: 0; font-size: 1rem; line-height: 1.35; }
p { margin: 0; }
a { color: var(--accent); }
#style-now { margin-bottom: 16px; }
h3, p { overflow-wrap: anywhere; } /* one long word must not widen a small phone's page */
section { padding: 28px 0; border-bottom: 1px solid var(--border); }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.small { font-size: 0.875rem; color: var(--muted); }
.warn { color: var(--warn); }
.icon {
  width: 1.25em;
  height: 1.25em;
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.with-icon { display: flex; align-items: flex-start; gap: 8px; }
.with-icon .icon { margin-top: 0.12em; }

/* The guide reads like the clips' own captions: the step to do now is lit up. */
.guide {
  position: sticky;
  top: 0;
  z-index: 5;
  background: var(--bg);
  border-block: 1px solid var(--border);
}
.guide > div { max-width: 1040px; margin: 0 auto; padding: 8px 16px 10px; }
.steps { display: flex; gap: 4px; margin: 0; padding: 0; list-style: none; }
.steps a {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  padding: 0 14px;
  border-radius: 6px;
  color: var(--muted);
  font-family: "Arial Black", -apple-system, "Segoe UI", Roboto, sans-serif;
  font-weight: 900;
  font-size: 0.95rem;
  text-decoration: none;
  white-space: nowrap;
}
.steps a.done { color: var(--text); }
.steps a[aria-current] { background: var(--mark); color: var(--mark-text); }
#hint { padding: 6px 2px 0; min-height: 2.1em; }
#hint.wait .icon { animation: turn 1s linear infinite; }
@keyframes turn { to { transform: rotate(360deg); } }

label { display: block; font-size: 0.9rem; font-weight: 600; }
input[type="text"], input[type="number"], select, textarea {
  width: 100%;
  min-height: 44px;
  margin-top: 4px;
  padding: 9px 11px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font: inherit; /* 16px or more, or iPhones zoom the page when a field is tapped */
  font-weight: 400;
}
input[type="checkbox"] { width: 22px; height: 22px; margin: 0; flex: none; }
input[type="range"] { width: 100%; min-height: 36px; margin: 0; }
button, .button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 44px;
  padding: 0 18px;
  border: 1px solid var(--accent);
  border-radius: 6px;
  background: var(--accent);
  color: var(--accent-text);
  font: inherit;
  font-weight: 700;
  text-decoration: none;
  cursor: pointer;
}
.quiet { background: transparent; border-color: var(--border); color: var(--text); font-weight: 600; }
button:disabled { opacity: 0.55; cursor: not-allowed; }
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr));
  gap: 14px;
  margin-top: 16px;
}
.checks { display: flex; flex-wrap: wrap; gap: 4px 22px; margin: 14px 0 18px; }
.checks label { display: inline-flex; align-items: center; gap: 9px; min-height: 40px; font-weight: 500; }
.note { display: grid; gap: 6px; margin-top: 14px; }

.offers, .alerts { margin: 16px 0 0; padding: 0; list-style: none; }
.offer {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 6px 20px;
  align-items: center;
  padding: 14px 0;
  border-top: 1px solid var(--border);
}
.offer strong { font-size: 1.15rem; }
.offer .actions { display: flex; gap: 8px; }
.new { padding: 1px 7px; border-radius: 4px; background: var(--mark); color: var(--mark-text); font-weight: 700; }
.alerts li { display: grid; grid-template-columns: auto 1fr; gap: 10px; padding: 12px 0; border-top: 1px solid var(--border); }
.alerts li.unread h3::after { content: " new"; color: var(--warn); font-size: 0.8rem; }
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.in-settings .guide, .in-settings main > section:not(#settings) { display: none; }
#settings h3 { margin: 26px 0 10px; font-size: 1.15rem; }
#settings label { max-width: 520px; }
#bell-count:empty { display: none; }
#bell-count { min-width: 1.5em; padding: 0 6px; border-radius: 999px; background: var(--mark); color: var(--mark-text); text-align: center; }

.hooks { margin: 0; padding: 0; list-style: none; }
.hook {
  display: grid;
  grid-template-columns: 132px 1fr;
  gap: 14px 18px;
  padding: 18px 0;
  border-top: 1px solid var(--border);
}
.frame {
  position: relative;
  align-self: start;
  aspect-ratio: 9 / 16;
  overflow: hidden;
  border-radius: 10px;
  background: #0b1120;
  cursor: pointer;
}
.frame:has(input:checked) { outline: 3px solid var(--mark); outline-offset: 2px; }
.frame img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.frame input { position: absolute; left: 8px; bottom: 8px; accent-color: var(--mark); }
.hook-text { display: grid; gap: 10px; align-content: start; min-width: 0; }
.hook-main { display: grid; gap: 4px; align-content: start; min-width: 0; }
.trims { display: grid; grid-template-columns: 1fr 1fr; gap: 4px 20px; }
.trims output { float: right; font-weight: 400; font-variant-numeric: tabular-nums; }
.tags { display: flex; flex-wrap: wrap; gap: 4px 12px; }

.clips {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr));
  gap: 28px 20px;
}
.clip { display: grid; gap: 10px; align-content: start; min-width: 0; }
.clip video { max-width: 100%; max-height: 62vh; aspect-ratio: 9 / 16; border-radius: 10px; background: #000; }
.clip ul { margin: 0; padding-left: 18px; }
.clip textarea { resize: vertical; }
.path { overflow-wrap: anywhere; }
details { margin-top: 18px; }
summary { min-height: 36px; cursor: pointer; font-weight: 600; }
.phone-link { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 8px 0; }
.phone-link a { color: var(--accent); font-size: 1.15rem; font-weight: 700; overflow-wrap: anywhere; }

@media (max-width: 640px) {
  .steps { justify-content: space-between; }
  .steps a { padding: 0 13px; }
  /* Icons alone fit a phone, so only the current step keeps its words. */
  .steps a:not([aria-current]) span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .hook { grid-template-columns: 108px 1fr; }
  .trims { grid-column: 1 / -1; }
  .hook-text { display: contents; }
  .banner-field, .tags { grid-column: 1 / -1; }
  #find, #go { width: 100%; }
  .offer { grid-template-columns: 1fr; }
  .offer .actions > * { flex: 1; }
}
@media (max-width: 350px) { .steps { gap: 0; } .steps a { padding: 0 6px; font-size: 0.85rem; } }
@media (prefers-reduced-motion: reduce) { #hint.wait .icon { animation: none; } }
</style>
</head>
<body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true">
  <symbol id="i-add" viewBox="0 0 24 24"><path d="M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></symbol>
  <symbol id="i-pick" viewBox="0 0 24 24"><path d="M4 7l1.6 1.6L8.5 5.5M4 16l1.6 1.6 2.9-3.1M12.5 7H20M12.5 16H20"/></symbol>
  <symbol id="i-render" viewBox="0 0 24 24"><rect x="6.5" y="3" width="11" height="18" rx="2"/><path d="M10.5 9v6l4.5-3z"/></symbol>
  <symbol id="i-save" viewBox="0 0 24 24"><path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 20h14"/></symbol>
  <symbol id="i-paid" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M14.6 9.2c-.5-.9-1.4-1.4-2.6-1.4-1.5 0-2.6.8-2.6 2s1 1.7 2.6 2.1 2.7.9 2.7 2.2-1.2 2.1-2.7 2.1c-1.3 0-2.3-.6-2.8-1.6M12 6v12"/></symbol>
  <symbol id="i-bell" viewBox="0 0 24 24"><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></symbol>
  <symbol id="i-gear" viewBox="0 0 24 24"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></symbol>
  <symbol id="i-next" viewBox="0 0 24 24"><path d="M5 12h13M12.5 6.5L18 12l-5.5 5.5"/></symbol>
  <symbol id="i-wait" viewBox="0 0 24 24"><path d="M12 4a8 8 0 1 0 8 8"/></symbol>
  <symbol id="i-done" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></symbol>
  <symbol id="i-warn" viewBox="0 0 24 24"><path d="M12 4L2.5 20h19zM12 10.5v4M12 17.2v.1"/></symbol>
  <symbol id="i-phone" viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.2"/><path d="M11 18.5h2"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/></symbol>
</svg>

<header>
  <h1>Clipping Engine Studio</h1>
  <div class="tools">
    <button id="bell" class="quiet" type="button"><svg class="icon" aria-hidden="true"><use href="#i-bell"></use></svg>Alerts <span id="bell-count"></span></button>
    <a id="gear" class="button quiet" href="#settings"><svg class="icon" aria-hidden="true"><use href="#i-gear"></use></svg>Settings</a>
    <button id="phone-open" class="quiet" type="button" hidden><svg class="icon" aria-hidden="true"><use href="#i-phone"></use></svg>Use on your phone</button>
  </div>
</header>

<nav class="guide" aria-label="Steps">
  <div>
    <ol class="steps">
      <li><a href="#paid"><svg class="icon" aria-hidden="true"><use href="#i-paid"></use></svg><span>Campaign</span></a></li>
      <li><a href="#add"><svg class="icon" aria-hidden="true"><use href="#i-add"></use></svg><span>Video</span></a></li>
      <li><a href="#pick"><svg class="icon" aria-hidden="true"><use href="#i-pick"></use></svg><span>Hooks</span></a></li>
      <li><a href="#render"><svg class="icon" aria-hidden="true"><use href="#i-render"></use></svg><span>Render</span></a></li>
      <li><a href="#save"><svg class="icon" aria-hidden="true"><use href="#i-save"></use></svg><span>Post</span></a></li>
    </ol>
    <p id="hint" class="with-icon" role="status" aria-live="polite"></p>
  </div>
</nav>

<main>
  <section id="phone" hidden aria-labelledby="phone-title">
    <h2 id="phone-title">Use on your phone</h2>
    <p>Connect your iPhone or Android phone to the same Wi-Fi, then open this link on it:</p>
    <div class="phone-link">
      <a id="phone-url" target="_blank" rel="noopener"></a>
      <button id="phone-copy" class="quiet" type="button"><svg class="icon" aria-hidden="true"><use href="#i-copy"></use></svg>Copy link</button>
    </div>
    <p class="small">Keep this computer on, because it does the rendering. If the page does not load, allow Python when the firewall asks. Anyone with this link can use the Studio until you close it.</p>
  </section>

  <section id="alerts" hidden aria-labelledby="alerts-title">
    <h2 id="alerts-title">Alerts</h2>
    <label for="alert-filter">Show<select id="alert-filter"></select></label>
    <ol id="alert-list" class="alerts"></ol>
    <p><a href="#settings">Choose your alerts in Settings</a></p>
  </section>

  <section id="settings" hidden aria-labelledby="settings-title">
    <h2 id="settings-title">Settings</h2>
    <p class="small">Everything is saved as you change it, for this computer and your phone.</p>

    <div class="look">
      <h3>Colors</h3>
      <label for="look">Look of the Studio<select id="look" data-setting="look"><option value="">Like my device</option><option value="light">Light</option><option value="dark">Dark</option><option value="night">Night, warm and dim</option></select></label>
    </div>

    <h3>Alerts</h3>
    <div id="alert-kinds" class="checks"></div>
    <label for="alert-rate">Only tell me about new campaigns that pay at least
      <select id="alert-rate"><option value="0">Anything</option><option value="1">$1 per 1,000 views</option><option value="1.5">$1.50 per 1,000 views</option><option value="2">$2 per 1,000 views</option></select>
    </label>
    <div class="checks"><label><input id="alert-phone" type="checkbox" /> Also send alerts to my phone</label></div>
    <p id="alert-phone-help" class="small" hidden></p>
    <div class="tools">
      <button id="alert-desktop" class="quiet" type="button" hidden>Show alerts on this computer</button>
      <button id="alert-test" class="quiet" type="button">Send a test alert</button>
    </div>

    <h3>Clip style</h3>
    <div id="style" class="checks">
      <label><input data-setting="jump_cuts" type="checkbox" /> Cut out silences</label>
      <label><input data-setting="burn_captions" type="checkbox" /> Captions</label>
      <label><input data-setting="opening_punch" type="checkbox" /> Push in during the first 1.5 s</label>
      <label><input data-setting="punch_zoom" type="checkbox" /> Zoom every 3 s (not with the blurred background)</label>
      <label><input data-setting="progress_bar" type="checkbox" /> Progress bar</label>
      <label><input data-setting="vignette" type="checkbox" /> Dark corners</label>
      <label id="hw" hidden><input data-setting="prefer_hw" type="checkbox" /> Use the Mac's video chip</label>
    </div>

    <h3>System check</h3>
    <ul id="system" class="small"></ul>
    <a class="button" href="#paid">Done</a>
  </section>

  <section id="paid" aria-labelledby="paid-title">
    <h2 id="paid-title">Campaign</h2>
    <p id="board-age" class="small" role="status"></p>
    <div class="fields">
      <label for="f-rate">Pays at least<select id="f-rate" data-setting="board_rate"><option value="0">Any rate</option><option value="1">$1 per 1,000 views</option><option value="1.5">$1.50 per 1,000 views</option><option value="2">$2 per 1,000 views</option></select></label>
      <label for="f-platform">Where you post<select id="f-platform" data-setting="board_platform"><option value="">Anywhere</option><option>TikTok</option><option>Instagram</option><option>YouTube</option><option>X</option></select></label>
      <label for="f-sort">Sort by<select id="f-sort" data-setting="board_sort"><option value="room">Most money left per clipper</option><option value="rate">Highest pay</option><option value="new">Newest</option></select></label>
    </div>
    <ol id="offers" class="offers"></ol>
    <button id="more" class="quiet" type="button" hidden>Show all</button>
  </section>

  <section id="add" aria-labelledby="add-title">
    <h2 id="add-title">Video</h2>
    <label for="source">Link to an approved video, or a file path on the computer
      <input id="source" type="text" inputmode="url" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="https://www.youtube.com/watch?v=..." />
    </label>
    <div class="fields">
      <label for="inbox">Or a file from the inbox folder<select id="inbox"></select></label>
      <label for="campaign">Campaign<select id="campaign"></select></label>
      <label for="count">How many hooks<input id="count" data-setting="top_n" type="number" min="1" max="15" value="5" /></label>
    </div>
    <div id="brief" class="note small" hidden></div>
    <div class="checks">
      <label><input id="ollama" type="checkbox" /> Let a local AI re-rank the hooks (needs Ollama)</label>
    </div>
    <button id="find" type="button">Find hooks</button>
  </section>

  <section id="pick" hidden aria-labelledby="pick-title">
    <h2 id="pick-title">Hooks</h2>
    <ol id="hooks" class="hooks"></ol>
  </section>

  <section id="render" hidden aria-labelledby="render-title">
    <h2 id="render-title">Render</h2>
    <label for="layout">Framing
      <select id="layout" data-setting="layout">
        <option value="blur">Whole picture on a blurred background</option>
        <option value="crop">Center crop</option>
        <option value="auto_speaker">Follow the speaker</option>
      </select>
    </label>
    <p id="style-now" class="small note"></p>
    <button id="go" type="button"></button>
  </section>

  <section id="save" hidden aria-labelledby="save-title">
    <h2 id="save-title">Post</h2>
    <div id="clips" class="clips"></div>
  </section>

</main>
<script>
const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
// Escapes quotes too, because titles and subtitles also end up inside attributes.
const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
const STEPS = ["paid", "add", "pick", "render", "save"];
const ALERT_ICONS = { campaign: "paid", budget: "warn", clip: "render", deadline: "clock" };
let info = { campaigns: [] };
let board = { offers: [], updated: 0, problem: "" };
let alerts = { items: [], categories: {}, muted: [] };
let lastAlert = null;
let showAll = false;
let session = null;
let videoLength = 0;
let poll = null;

async function api(url, body) {
  const options = body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

// Light up the step to do now, tick off the ones before it, and say what happens next.
function guide(step, text, state = "next") {
  const now = STEPS.indexOf(step);
  all(".steps a").forEach((link, i) => {
    link.classList.toggle("done", i < now);
    if (i === now) link.setAttribute("aria-current", "step");
    else link.removeAttribute("aria-current");
    link.querySelector("use").setAttribute("href", "#i-" + (i < now ? "done" : STEPS[i]));
  });
  $("hint").className = "with-icon " + state;
  $("hint").innerHTML = icon(state) + `<span>${esc(text)}</span>`;
}

function busy(on) {
  $("find").disabled = on;
  $("go").disabled = on;
}

function follow(jobId, step, onDone) {
  let misses = 0;
  clearInterval(poll);
  poll = setInterval(async () => {
    let job;
    try {
      job = await api("/api/job/" + encodeURIComponent(jobId));
      misses = 0;
    } catch (err) {
      // A phone waking up often drops one request while the job keeps running.
      if (++misses < 5) return;
      job = { status: "error", message: "Lost contact with the Studio. Check that it is still running, then reload." };
    }
    if (job.status === "running") return guide(step, job.message, "wait");
    clearInterval(poll);
    busy(false);
    if (job.status === "error") return guide(step, job.message, "warn");
    onDone(job.result);
  }, 1000);
}

function activeCampaign() {
  return info.campaigns.find((c) => c.name === $("campaign").value);
}

function limitsText(c) {
  if (c.min_sec != null && c.max_sec != null) return `${c.min_sec} to ${c.max_sec} s`;
  if (c.min_sec != null) return `at least ${c.min_sec} s`;
  return c.max_sec != null ? `up to ${c.max_sec} s` : "";
}

function showBrief() {
  const c = activeCampaign();
  $("brief").hidden = !c;
  if (!c) return;
  const rules = [
    limitsText(c) && "Clip length: " + limitsText(c),
    c.required_hashtags.length && "Hashtags: " + c.required_hashtags.join(" "),
    c.credit_note && "Must also say: " + c.credit_note,
    c.brief_rules && "Rules: " + c.brief_rules,
  ].filter(Boolean);
  $("brief").innerHTML =
    c.warnings.map((w) => `<p class="with-icon warn">${icon("warn")}<span>${esc(w)}</span></p>`).join("") +
    rules.map((r) => `<p>${esc(r)}</p>`).join("");
}

function showHooks(result) {
  videoLength = result.duration;
  if (!result.candidates.length) {
    ["pick", "render"].forEach((id) => { $(id).hidden = true; });
    const [low, high] = result.limits;
    return guide("add", `No clip of ${low} to ${high} s fits this video. Try a longer video or another campaign.`, "warn");
  }
  $("hooks").innerHTML = result.candidates.map((c, i) => `
    <li class="hook" data-rank="${c.rank}" data-start="${c.start}" data-end="${c.end}">
      <label class="frame">
        <img class="shot" alt="" loading="lazy" />
        <img class="banner-preview" alt="" />
        <input class="pick" type="checkbox" ${i < 3 ? "checked" : ""} aria-label="Use hook ${c.rank}" />
      </label>
      <div class="hook-text">
        <div class="hook-main">
          <h3>${esc(c.hook_text || c.suggested_title)}</h3>
          <p class="small">Hook ${c.rank}, score ${c.score.toFixed(1)}</p>
          <p class="small window"></p>
        </div>
        <label class="banner-field">Banner on the first frame
          <input class="banner" type="text" maxlength="120" value="${esc(c.suggested_title)}" />
        </label>
        <div class="trims">
          <label>Start <output></output>
            <input class="trim-start" type="range" step="0.1" value="0" min="${-Math.floor(Math.min(3, c.start) * 10) / 10}" max="3" />
          </label>
          <label>End <output></output>
            <input class="trim-end" type="range" step="0.1" value="0" min="-3" max="${Math.max(0, Math.min(3, videoLength - c.end))}" />
          </label>
        </div>
        <p class="tags small">${c.reasons.map((r) => `<span>${esc(r)}</span>`).join("")}</p>
      </div>
    </li>
  `).join("");
  ["pick", "render"].forEach((id) => { $(id).hidden = false; });
  all(".hook").forEach((row) => { describe(row); preview(row); });
  countPicks();
  const skipped = $("ollama").checked && !result.candidates[0].reasons.includes("ollama_rerank");
  guide("pick", `Tick the hooks you want, check the banner and trim, then press Render.${skipped ? " Ollama was not available, so this is the standard ranking." : ""}`);
  $("pick").scrollIntoView();
}

function trimmed(row) {
  const shift = (name) => Number(row.querySelector(".trim-" + name).value);
  return {
    start: Math.max(0, Number(row.dataset.start) + shift("start")),
    end: Math.min(videoLength, Number(row.dataset.end) + shift("end")),
    shifts: { start: shift("start"), end: shift("end") },
  };
}

function describe(row) {
  const { start, end, shifts } = trimmed(row);
  const signed = (n) => (n > 0 ? "+" : "") + n.toFixed(1) + " s";
  const [startOut, endOut] = all("output", row);
  startOut.textContent = signed(shifts.start);
  endOut.textContent = signed(shifts.end);
  const length = end - start;
  const c = activeCampaign();
  const off = c && ((c.min_sec != null && length < c.min_sec - 0.05) || (c.max_sec != null && length > c.max_sec + 0.05));
  const out = row.querySelector(".window");
  out.classList.toggle("warn", Boolean(off));
  out.textContent = `${start.toFixed(1)} s to ${end.toFixed(1)} s, ${length.toFixed(1)} s long` + (off ? `. The brief asks for ${limitsText(c)}.` : "");
}

function preview(row) {
  const text = row.querySelector(".banner").value.trim();
  const banner = row.querySelector(".banner-preview");
  banner.hidden = !text;
  if (text) banner.src = "/api/banner?text=" + encodeURIComponent(text);
  const shot = `/api/frame?session=${session}&t=${trimmed(row).start.toFixed(1)}`;
  const img = row.querySelector(".shot");
  if (img.getAttribute("src") !== shot) img.src = shot;
}

function countPicks() {
  const picks = all(".pick:checked").length;
  $("go").textContent = picks === 1 ? "Render 1 clip" : `Render ${picks} clips`;
}

$("hooks").addEventListener("input", (event) => {
  const row = event.target.closest(".hook");
  if (event.target.matches(".pick")) return countPicks();
  describe(row);
  clearTimeout(row.timer);
  row.timer = setTimeout(() => preview(row), 250);
});

function showClips(items) {
  if (!items.length) return;
  $("save").hidden = false;
  $("clips").innerHTML = items.map((item) => {
    // The stamp makes the browser load a re-rendered clip instead of its old copy.
    const url = `/api/video?path=${encodeURIComponent(item.video_path)}&v=${Date.now()}`;
    const report = item.compliance || { passed: true, checks: [], warnings: [] };
    const failed = report.checks.filter((check) => !check.ok);
    return `
      <article class="clip">
        <video controls playsinline preload="metadata" src="${esc(url)}#t=0.1"></video>
        <h3>${esc(item.suggested_title)}</h3>
        <p class="with-icon small ${report.passed ? "" : "warn"}">${icon(report.passed ? "done" : "warn")}<span>${item.duration} s. ${report.passed ? "All checks passed." : "Fix first: " + esc(failed.map((f) => `${f.name} ${f.detail}`).join(", "))}</span></p>
        <a class="button" href="${esc(url)}&amp;download=1" download>${icon("save")}Save clip</a>
        <button class="quiet posted" type="button" data-title="${esc(item.suggested_title)}" data-url="${esc(item.campaign_url || "")}">${icon("clock")}I posted it</button>
        ${item.post_caption ? `<label>Post text<textarea readonly rows="4">${esc(item.post_caption)}</textarea></label>
        <button class="quiet copy" type="button">${icon("copy")}Copy post text</button>` : ""}
        <details><summary>Before you post</summary>
          <ul class="small">${report.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
          <p class="small path">For data/metrics.csv, hook_type: ${esc((item.reasons || []).join(";"))}</p>
          <p class="small path">${esc(item.video_path)}</p>
        </details>
      </article>
    `;
  }).join("");
  // Browsers only allow clipboard access on this computer or over https; the text stays selectable.
  if (!navigator.clipboard) all(".copy").forEach((b) => b.remove());
}

$("clips").addEventListener("click", async (event) => {
  const posted = event.target.closest(".posted");
  if (posted) {
    try {
      const { submit_by: until } = await api("/api/posted", { title: posted.dataset.title, url: posted.dataset.url });
      const time = new Date(until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      posted.disabled = true;
      posted.innerHTML = icon("clock") + `Submit the link by ${time}`;
      guide("save", `Now paste the post's link on the campaign page, by ${time}. Content Rewards refuses posts older than 30 minutes.`);
    } catch (err) {
      guide("save", err.message, "warn");
    }
    return;
  }
  const button = event.target.closest(".copy");
  if (!button) return;
  await navigator.clipboard.writeText(button.closest(".clip").querySelector("textarea").value);
  button.innerHTML = icon("done") + "Copied";
});

$("inbox").addEventListener("change", (event) => { if (event.target.value) $("source").value = event.target.value; });
$("campaign").addEventListener("change", () => { showBrief(); all(".hook").forEach(describe); });

$("find").addEventListener("click", async () => {
  const source = $("source").value.trim();
  if (!source) return guide("add", "Paste a link or choose a file from the inbox folder first.", "warn");
  busy(true);
  guide("add", "Getting the video...", "wait");
  try {
    const job = await api("/api/analyze", {
      source,
      top_n: Number($("count").value) || 5,
      campaign: $("campaign").value,
      ollama: $("ollama").checked,
    });
    follow(job.job_id, "add", (result) => { session = job.session_id; showHooks(result); });
  } catch (err) {
    busy(false);
    guide("add", err.message, "warn");
  }
});

$("go").addEventListener("click", async () => {
  const rows = all(".hook").filter((row) => row.querySelector(".pick").checked);
  if (!rows.length) return guide("pick", "Tick at least one hook first.", "warn");
  const request = { session_id: session, layout: $("layout").value, ranks: [], banners: {}, trims: {} };
  rows.forEach((row) => {
    const rank = row.dataset.rank;
    request.ranks.push(Number(rank));
    request.banners[rank] = row.querySelector(".banner").value;
    request.trims[rank] = trimmed(row).shifts;
  });
  all("#style [data-setting]").forEach((box) => { request[box.dataset.setting] = box.checked; });
  busy(true);
  guide("render", "Starting...", "wait");
  try {
    const job = await api("/api/render", request);
    follow(job.job_id, "render", (result) => {
      showClips(result.rendered);
      const fallback = result.rendered.some((r) => r.layout !== request.layout);
      guide("save", (info.on_phone
        ? "Press Save clip, then post it. On an iPhone, open the download and choose Share, then Save Video."
        : "Watch each clip, press Save clip, post it, then log its views in data/metrics.csv.")
        + (fallback ? " Some clips had no face to follow, so they use the center crop." : ""));
      $("save").scrollIntoView();
    });
  } catch (err) {
    busy(false);
    guide("pick", err.message, "warn");
  }
});

$("phone-open").addEventListener("click", async () => {
  try {
    const { url } = await api("/api/phone", {});
    $("phone-url").href = $("phone-url").textContent = url;
    $("phone").hidden = false;
    $("phone").scrollIntoView();
  } catch (err) {
    guide("add", err.message, "warn");
  }
});
$("phone-copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText($("phone-url").textContent);
  $("phone-copy").innerHTML = icon("done") + "Copied";
});

function ageInDays(age) {
  const match = /^([0-9]+)(d|w|mo|y)$/.exec(age);
  return match ? Number(match[1]) * { d: 1, w: 7, mo: 30, y: 365 }[match[2]] : 0;
}

const money = (n) => "$" + Math.round(n).toLocaleString("en-US");

function payText(o) {
  if (o.kind === "pool") return `<strong>${money(o.budget_usd || 0)}</strong> prize pool, shared by views`;
  const rate = o.rate_usd % 1 ? o.rate_usd.toFixed(2) : o.rate_usd;
  return `<strong>$${rate}</strong> per ${o.kind === "post" ? "post" : "1,000 views"}`;
}

function drawBoard() {
  const minutes = Math.round((Date.now() / 1000 - board.updated) / 60);
  const age = minutes < 1 ? "just now" : minutes < 60 ? `${minutes} min ago` : `${Math.round(minutes / 60)} h ago`;
  const source = " From Content Rewards. For MrBeast's Vyro, turn on its own email alerts.";
  if (!board.updated) $("board-age").textContent = board.problem === "offline" ? "You are offline. The list loads by itself once you are back online." : "Loading the campaign list...";
  else if (board.problem === "offline") $("board-age").textContent = `You are offline. This list is from ${age} and updates by itself once you are back online.`;
  else $("board-age").textContent = (board.problem ? board.problem + " " : "") + `Updated ${age}, and again every half hour.` + source;

  const floor = Number($("f-rate").value);
  const platform = $("f-platform").value;
  const mine = new Set(info.campaigns.map((c) => c.url));
  const list = board.offers.filter((o) =>
    (o.kind === "pool" || o.rate_usd >= floor) &&
    (!platform || o.platforms.includes(platform)) &&
    (o.left_pct == null || o.left_pct >= 10));
  const orders = {
    room: (a, b) => (b.left_per_clipper ?? -1) - (a.left_per_clipper ?? -1),
    rate: (a, b) => (b.rate_usd ?? 0) - (a.rate_usd ?? 0),
    new: (a, b) => ageInDays(a.age) - ageInDays(b.age),
  };
  list.sort(orders[$("f-sort").value]);
  $("offers").innerHTML = (showAll ? list : list.slice(0, 8)).map((o) => `
    <li class="offer">
      <div>
        <h3>${esc(o.name)}</h3>
        <p>${payText(o)}</p>
        <p class="small">${o.left_usd == null ? "Shared" : `${money(o.left_usd)} of ${money(o.budget_usd)} left, shared`} by ${o.clippers === 1 ? "1 clipper" : `${o.clippers.toLocaleString("en-US")} clippers`} so far.</p>
        <p class="small">${ageInDays(o.age) <= 2 ? `<span class="new">New</span> ` : ""}${esc(o.platforms.join(", "))}</p>
        ${o.by_country ? `<p class="small warn with-icon">${icon("warn")}<span>Pays only for viewers in some countries. Check yours first.</span></p>` : ""}
      </div>
      <div class="actions">
        <a class="button quiet" href="${esc(o.url)}" target="_blank" rel="noopener">Open campaign</a>
        ${mine.has(o.url) ? `<button type="button" disabled>In your list</button>` : `<button class="use" type="button" data-id="${esc(o.id)}">Use it</button>`}
      </div>
    </li>
  `).join("");
  $("more").hidden = showAll || list.length <= 8;
  $("more").textContent = `Show all ${list.length}`;
}

async function loadBoard() {
  try { board = await api("/api/board"); } catch (err) { return; }
  drawBoard();
}

$("offers").addEventListener("click", async (event) => {
  const button = event.target.closest(".use");
  if (!button) return;
  button.disabled = true;
  try {
    const { campaign } = await api("/api/board/use", { id: button.dataset.id });
    await loadInfo();
    $("campaign").value = campaign;
    showBrief();
    drawBoard();
    guide("add", "Saved to your campaigns. Open the campaign page to join it and get its video and rules, then add that video here.");
    $("add").scrollIntoView();
  } catch (err) {
    button.disabled = false;
    guide("paid", err.message, "warn");
  }
});
// Every control with data-setting is remembered by the Studio.
function drawSettings() {
  all("[data-setting]").forEach((field) => {
    const value = info.settings[field.dataset.setting];
    if (field.type === "checkbox") field.checked = value;
    else field.value = value;
  });
  document.documentElement.dataset.look = info.settings.look;
  const on = all("#style label:not([hidden])").filter((label) => label.querySelector("input").checked).map((label) => label.textContent.trim());
  $("style-now").innerHTML = `Style: ${esc(on.join(", ") || "plain")}. <a href="#settings">Change it in Settings</a>`;
}
document.addEventListener("change", async (event) => {
  const field = event.target;
  if (!field.dataset.setting) return;
  const value = field.type === "checkbox" ? field.checked : field.type === "number" ? Math.max(1, Math.min(15, Math.round(Number(field.value)) || 5)) : field.value;
  try { info.settings = await api("/api/settings", { [field.dataset.setting]: value }); } catch (err) { /* keep the choice for this visit */ }
  drawSettings();
});
// A real address (#settings), so the phone's back button leaves the page.
function route() {
  const open = location.hash === "#settings";
  document.body.classList.toggle("in-settings", open);
  $("settings").hidden = !open;
  if (open) { drawAlertSettings(); scrollTo(0, 0); }
}
window.addEventListener("hashchange", route);
["f-rate", "f-platform", "f-sort"].forEach((id) => $(id).addEventListener("change", drawBoard));
$("more").addEventListener("click", () => { showAll = true; drawBoard(); });

function drawAlerts() {
  const kind = $("alert-filter").value;
  const items = alerts.items.filter((item) => !kind || item.category === kind);
  $("alert-list").innerHTML = items.map((item) => `
    <li class="${item.read ? "" : "unread"}">${icon(ALERT_ICONS[item.category])}
      <div>
        <h3>${esc(item.title)}</h3>
        <p class="small">${esc(item.body)}</p>
        <p class="small">${esc(new Date(item.at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }))}${item.url ? `. <a href="${esc(item.url)}" target="_blank" rel="noopener">Open campaign</a>` : ""}</p>
      </div>
    </li>`).join("") || `<li><span></span><p>Nothing here yet. New campaigns, budgets running out, finished clips and deadlines show up here.</p></li>`;
}

function drawAlertSettings() {
  const names = Object.entries(alerts.categories);
  $("alert-kinds").innerHTML = names.map(([id, name]) => `<label><input type="checkbox" data-kind="${esc(id)}" ${alerts.muted.includes(id) ? "" : "checked"} /> ${esc(name)}</label>`).join("");
  $("alert-rate").value = String(alerts.min_rate);
  $("alert-phone").checked = Boolean(alerts.topic);
  $("alert-phone-help").hidden = !alerts.topic;
  $("alert-phone-help").textContent = `Install the free ntfy app on your phone, tap +, and enter this name: ${alerts.topic}. Alerts then travel through ntfy.sh, a public service, so keep the name to yourself. Your computer has to be on with the Studio running.`;
  // Browsers only allow this on the computer itself, not on a phone over Wi-Fi.
  $("alert-desktop").hidden = !("Notification" in window) || !window.isSecureContext || Notification.permission === "granted";
}

async function loadAlerts() {
  try { alerts = await api("/api/notifications"); } catch (err) { return; }
  $("bell-count").textContent = alerts.unread || "";
  const newest = alerts.items.length ? alerts.items[0].id : 0;
  if (lastAlert !== null && "Notification" in window && Notification.permission === "granted") {
    alerts.items.filter((item) => item.id > lastAlert).forEach((item) => {
      const note = new Notification(item.title, { body: item.body, tag: "clip-" + item.id });
      note.onclick = () => { window.focus(); if (item.url) window.open(item.url, "_blank", "noopener"); };
    });
  }
  if (newest !== lastAlert && !$("alerts").hidden) drawAlerts();
  lastAlert = newest;
}

$("bell").addEventListener("click", async () => {
  $("alerts").hidden = !$("alerts").hidden;
  if ($("alerts").hidden) return;
  const names = Object.entries(alerts.categories);
  $("alert-filter").innerHTML = `<option value="">Everything</option>` + names.map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
  drawAlerts();
  if (location.hash === "#settings") location.hash = "alerts";
  $("alerts").scrollIntoView();
  await api("/api/notifications", { read: true });
  $("bell-count").textContent = "";
});
$("alert-filter").addEventListener("change", drawAlerts);
$("alert-desktop").addEventListener("click", async () => { await Notification.requestPermission(); drawAlertSettings(); });
$("alert-test").addEventListener("click", async () => {
  await api("/api/notifications", { test: true });
  await loadAlerts();
  $("alert-test").innerHTML = icon("done") + "Sent. Look under Alerts" + (alerts.topic ? " and on your phone" : "");
});
$("settings").addEventListener("change", async (event) => {
  if (event.target.dataset.setting) return;
  alerts = await api("/api/notifications", {
    muted: all("[data-kind]").filter((box) => !box.checked).map((box) => box.dataset.kind),
    min_rate: Number($("alert-rate").value),
    phone: $("alert-phone").checked,
  });
  drawAlertSettings();
});

async function start() {
  guide("paid", "Pick a campaign that pays, or go straight to Video if you already have one.");
  await loadInfo();
  drawSettings();
  route();
  showClips(info.latest_renders);
  await Promise.all([loadBoard(), loadAlerts()]);
  setInterval(loadBoard, 60000);
  setInterval(loadAlerts, 20000);
  // A phone that wakes up, or a laptop back online, should not wait for the next round.
  const again = () => { if (!document.hidden) { loadBoard(); loadAlerts(); } };
  window.addEventListener("online", again);
  document.addEventListener("visibilitychange", again);
}

async function loadInfo() {
  info = await api("/api/info");
  $("inbox").innerHTML = `<option value="">${info.inbox_files.length ? "Choose a file" : "The inbox folder is empty"}</option>` +
    info.inbox_files.map((f) => `<option value="${esc(f.path)}">${esc(f.name)} (${f.size_mb} MB)</option>`).join("");
  $("campaign").innerHTML = `<option value="">${info.campaigns.length ? "No campaign" : "No active campaigns in data/campaigns.csv"}</option>` +
    info.campaigns.map((c) => {
      const facts = [c.cpm_usd && `$${c.cpm_usd} CPM`, c.pool_remaining_pct != null && `${c.pool_remaining_pct}% left`].filter(Boolean);
      return `<option value="${esc(c.name)}">${esc(c.name + (facts.length ? ` (${facts.join(", ")})` : ""))}</option>`;
    }).join("");
  $("phone-open").hidden = info.on_phone;
  $("hw").hidden = !info.videotoolbox;
  $("layout").querySelector("[value=auto_speaker]").textContent = "Follow the speaker" + (info.face_finder ? "" : " (needs mediapipe, see Settings)");
  $("system").innerHTML = [
    ["Banner and captions", info.pillow, "pillow"],
    ["Follow the speaker" + (info.face_finder ? " with " + info.face_finder : ""), info.face_finder, "mediapipe"],
    ["Speech to text, only for videos without subtitles", info.mlx_whisper || info.faster_whisper, info.mac ? "mlx-whisper" : "faster-whisper"],
  ].map(([name, ok, tool]) => `<li class="path">${ok ? "Ready" : "Not installed"}: ${esc(name)}${ok ? "" : `. Install with: ${esc(info.pip)} ${tool}`}</li>`).join("");
}
start().catch((err) => guide("paid", err.message, "warn"));
</script>
</body>
</html>
"""


def _trim(clip: ClipCandidate, shift: dict[str, Any], video_length: float) -> ClipCandidate:
    """Move a clip's start and end by up to MAX_TRIM_SEC each, staying inside the video."""

    def limited(side: str) -> float:
        return max(-MAX_TRIM_SEC, min(MAX_TRIM_SEC, float(shift.get(side, 0.0))))

    start = round(max(0.0, clip.start + limited("start")), 2)
    end = round(min(video_length, clip.end + limited("end")), 2)
    return replace(clip, start=start, end=end) if end - start >= 1.0 else clip


def _still(video_path: Path, at_sec: float) -> bytes:
    """Return a small 9:16 JPEG of the source, so a trim can be judged by eye."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{at_sec:.3f}", "-i", str(video_path), "-frames:v", "1"]
    cmd += ["-vf", "scale=270:480:force_original_aspect_ratio=increase,crop=270:480"]
    return subprocess.run([*cmd, "-f", "mjpeg", "-"], check=True, capture_output=True).stdout


def _lan_address() -> str:
    """Return this computer's address on the local network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]


def _check_settings(wish: dict[str, Any]) -> dict[str, Any]:
    """Return the settings unchanged, or raise ValueError for an unknown name or value."""
    for name, value in wish.items():
        known = name in SETTINGS and type(value) is type(SETTINGS[name])
        if not known or (name == "look" and value not in LOOKS):
            raise ValueError(f"unknown setting {name}={value!r}"[:200])
    return wish


class StudioServer(ThreadingHTTPServer):
    """HTTP server that can require a key from every visitor."""

    access_key: Optional[str] = None
    # On Windows, address reuse would let a second Studio silently share the port.
    allow_reuse_address = os.name != "nt"


class StudioState:
    """Thread-safe in-memory state for background analyze/render jobs."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.inbox_dir = self.root / "inbox"
        self.work_dir = self.root / "work"
        self.output_dir = self.root / "output"
        self.data_dir = self.root / "data"
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.sessions: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.phone_server: Optional[StudioServer] = None
        self.notifier = Notifier(self.work_dir / "notifications.json")
        self.board = Board(self.root, self.notifier)
        self.settings_path = self.work_dir / "settings.json"
        self.settings = dict(SETTINGS)
        if self.settings_path.is_file():
            try:
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
                self.settings.update(_check_settings(saved))
            except (ValueError, AttributeError):
                print(f"{self.settings_path} was damaged, so the Studio uses its defaults.")

    def change_settings(self, wish: dict[str, Any]) -> dict[str, Any]:
        """Remember the user's choices and return all of them."""
        _check_settings(wish)
        with self.lock:
            self.settings.update(wish)
            self.settings_path.write_text(json.dumps(self.settings, indent=1), encoding="utf-8")
            return dict(self.settings)

    def open_phone_access(self, handler: type[BaseHTTPRequestHandler]) -> str:
        """Serve the Studio on the local network behind a random key and return the link."""
        address = _lan_address()  # looked up every time, because a laptop changes networks
        with self.lock:
            if self.phone_server is None:
                self.phone_server = StudioServer((_PHONE_BIND, 0), handler)
                self.phone_server.access_key = secrets.token_hex(4)
                threading.Thread(target=self.phone_server.serve_forever, daemon=True).start()
            server = self.phone_server
        return f"http://{address}:{server.server_port}/?key={server.access_key}"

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

        def _send_bytes(self, mime: str, raw: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_video(self, target: Path, download: bool) -> None:
            """Stream a clip. Safari and iPhones only play video from servers that honor byte ranges."""
            size = target.stat().st_size
            first, last = 0, size - 1
            wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
            partial = bool(wanted and (wanted[1] or wanted[2]))
            if partial and wanted[1]:
                first = int(wanted[1])
                last = min(last, int(wanted[2])) if wanted[2] else last
            elif partial:
                first = max(0, size - int(wanted[2]))
            if first > last:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "video/mp4")
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            if download:
                name = f"{target.parent.name}_{target.name}"
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            with target.open("rb") as fh:
                fh.seek(first)
                left = last - first + 1
                while left > 0:
                    chunk = fh.read(min(262_144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _allowed(self) -> bool:
            """Refuse other websites and, on the network port, anyone without the key."""
            host = self.headers.get("Host", "")
            if self.headers.get("Origin", f"http://{host}") != f"http://{host}":
                return False
            key = self.server.access_key
            if key is None:
                return host.split(":")[0] in {"127.0.0.1", "localhost"}
            return f"studio_key={key}" in self.headers.get("Cookie", "").split("; ")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return body

        def do_GET(self) -> None:  # noqa: N802
            try:
                self._get()
            except ConnectionError:
                pass  # the browser closed a video or preview it no longer needs

        def _get(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            key = self.server.access_key
            if key is not None and secrets.compare_digest(query.get("key", "").encode(), key.encode()):
                # Swap the key in the link for a cookie, so it does not stay in the address bar.
                self.send_response(303)
                self.send_header("Set-Cookie", f"studio_key={key}; HttpOnly; SameSite=Lax; Path=/")
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if not self._allowed():
                self._send_json(403, {"error": "Open the link shown in the Studio on your computer."})
                return
            if parsed.path in {"/", "/index.html"}:
                # The look is part of the page itself, so a dark room never gets a white flash.
                look = f'<html lang="en" data-look="{state.settings["look"]}">'
                page = _STUDIO_HTML.replace('<html lang="en">', look, 1)
                self._send_bytes("text/html; charset=utf-8", page.encode("utf-8"))
                return

            if parsed.path == "/api/info":
                self._send_json(
                    200,
                    {
                        "mac": sys.platform == "darwin",
                        "pip": f"{sys.executable} -m pip install",
                        "settings": state.settings,
                        "on_phone": key is not None,
                        "videotoolbox": has_videotoolbox(),
                        "pillow": has_pillow(),
                        "face_finder": face_backend(),
                        "mlx_whisper": has_mlx_whisper(),
                        "faster_whisper": has_faster_whisper(),
                        "campaigns": [c.to_dict() for c in state.board.campaigns()],
                        "inbox_files": state.list_inbox(),
                        "latest_renders": state.latest_renders(),
                    },
                )
                return

            if parsed.path == "/api/board":
                board = state.board
                self._send_json(
                    200,
                    {
                        "updated": board.state["updated"],
                        "offers": board.state["offers"],
                        "problem": board.problem,
                        "site": SITE,
                    },
                )
                return

            if parsed.path == "/api/notifications":
                self._send_json(200, state.notifier.view())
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
                raw_path = query.get("path", "")
                target = Path(raw_path)
                if not raw_path or not state.is_allowed_video(target):
                    self._send_json(403, {"error": "Forbidden video path"})
                    return
                self._send_video(target, download="download" in query)
                return

            if parsed.path == "/api/banner":
                with tempfile.TemporaryDirectory(prefix="banner_") as tmp:
                    png = render_hook_banner_png(query.get("text", ""), Path(tmp) / "banner.png")
                    if png is None:
                        self._send_json(404, {"error": "No banner: the text is empty or Pillow is missing"})
                        return
                    self._send_bytes("image/png", png.read_bytes())
                return

            if parsed.path == "/api/frame":
                with state.lock:
                    sess = state.sessions.get(query.get("session", ""))
                try:
                    if sess is None:
                        raise ValueError("Session expired, analyze the video again")
                    self._send_bytes("image/jpeg", _still(sess["ingest"].video_path, float(query["t"])))
                except (KeyError, ValueError, subprocess.CalledProcessError) as exc:
                    self._send_json(404, {"error": f"No frame: {exc}"})
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if not self._allowed():
                # Closing with unread data resets the connection on Windows and loses this answer.
                length = self.headers.get("Content-Length", "0")
                self.rfile.read(min(int(length), 65_536) if length.isdigit() else 0)
                self._send_json(403, {"error": "Open the link shown in the Studio on your computer."})
                return
            try:
                self._post(parsed.path, self._read_json())
            except (TypeError, ValueError, AttributeError) as exc:
                self._send_json(400, {"error": f"Invalid request: {exc}"})

        def _post(self, path: str, body: dict[str, Any]) -> None:
            if path == "/api/phone":
                try:
                    self._send_json(200, {"url": state.open_phone_access(Handler)})
                except OSError as exc:
                    self._send_json(503, {"error": f"This computer is not on a network ({exc})."})
                return

            if path == "/api/board/use":
                self._send_json(200, {"campaign": state.board.use(str(body.get("id", "")))})
                return

            if path == "/api/settings":
                self._send_json(200, state.change_settings(body))
                return

            if path == "/api/notifications":
                state.notifier.change(body)
                self._send_json(200, state.notifier.view())
                return

            if path == "/api/posted":
                title, url = str(body.get("title", ""))[:120], str(body.get("url", ""))
                url = url if url.startswith("https://") else ""
                now = time.time()
                state.notifier.remind(
                    now + 20 * 60,
                    "deadline",
                    f"10 minutes left to submit: {title}",
                    "Paste the post's link on the campaign page. Late links are not accepted.",
                    url,
                )
                self._send_json(200, {"submit_by": now + 30 * 60})
                return

            if path == "/api/analyze":
                source = str(body.get("source", "")).strip()
                if not source:
                    self._send_json(400, {"error": "Source URL or file path required"})
                    return
                if self.server.access_key is not None and not is_url(source):
                    # Someone on the network may use links and the inbox, not every file on this computer.
                    if Path(source).expanduser().resolve().parent != state.inbox_dir.resolve():
                        self._send_json(403, {"error": "From a phone, use a link or a file from the inbox folder."})
                        return
                top_n = max(1, min(15, int(body.get("top_n", 5))))
                use_ollama = bool(body.get("ollama", False))
                campaign = None
                if body.get("campaign"):
                    campaign = find_campaign(state.board.campaigns(), str(body["campaign"]))
                min_sec, max_sec = clip_limits(campaign)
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
                        candidates = select_clips(
                            ingest.video_path,
                            meta,
                            segments,
                            cuts,
                            top_n=top_n,
                            min_clip_sec=min_sec,
                            max_clip_sec=max_sec,
                            hook_weights=load_hook_weights(state.data_dir / "hook_weights.json"),
                            use_ollama=use_ollama,
                        )
                        with state.lock:
                            state.sessions[session_id] = {
                                "ingest": ingest,
                                "meta": meta,
                                "segments": segments,
                                "candidates": candidates,
                                "scene_cuts": cuts,
                                "campaign": campaign,
                            }
                        state.update_job(
                            job_id,
                            "done",
                            f"Found {len(candidates)} hook(s).",
                            {
                                "candidates": [c.to_dict() for c in candidates],
                                "duration": meta.duration,
                                "limits": [min_sec, max_sec],
                            },
                        )
                    except Exception as exc:
                        state.update_job(job_id, "error", str(exc))

                threading.Thread(target=_run_analyze, daemon=True).start()
                self._send_json(202, {"session_id": session_id, "job_id": job_id})
                return

            if path == "/api/render":
                session_id = str(body.get("session_id", ""))
                with state.lock:
                    sess = state.sessions.get(session_id)
                if sess is None:
                    self._send_json(404, {"error": "Session expired, analyze the video again"})
                    return
                selected_ranks = {int(r) for r in body.get("ranks", [])}
                banners: dict[str, str] = dict(body.get("banners", {}))
                layout = body.get("layout") if body.get("layout") in LAYOUTS else "blur"
                options = {
                    "jump_cuts": bool(body.get("jump_cuts", True)),
                    "burn_captions": bool(body.get("burn_captions", True)),
                    "punch_zoom": bool(body.get("punch_zoom", False)),
                    "prefer_hw": bool(body.get("prefer_hw", True)),
                    "opening_punch": bool(body.get("opening_punch", False)),
                    "progress_bar": bool(body.get("progress_bar", False)),
                    "vignette": bool(body.get("vignette", False)),
                }
                trims: dict[str, dict[str, Any]] = dict(body.get("trims", {}))
                video_length = sess["meta"].duration
                picks = [
                    _trim(c, trims.get(str(c.rank), {}), video_length)
                    for c in sess["candidates"]
                    if c.rank in selected_ranks
                ]
                if not picks:
                    self._send_json(400, {"error": "No matching candidates selected"})
                    return

                job_id = state.new_job(f"Rendering 0/{len(picks)} clips...")

                def _run_render() -> None:
                    try:
                        ingest = sess["ingest"]
                        meta = sess["meta"]
                        campaign = sess["campaign"]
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
                                has_audio=meta.has_audio,
                                hook_banner_text=banner_text,
                                scene_cuts=sess["scene_cuts"],
                                min_duration=(campaign.min_sec or 0.0) if campaign else 0.0,
                                **options,
                            )
                            item = clip.to_dict()
                            item["compliance"] = audit_rendered_clip(
                                Path(clip.video_path), require_audio=meta.has_audio, campaign=campaign
                            ).to_dict()
                            if campaign is not None:
                                item["post_caption"] = post_caption(banner_text or cand.suggested_title, campaign)
                                item["campaign_url"] = campaign.url
                            rendered_items.append(item)

                        kit = {
                            "source": str(ingest.video_path),
                            "slug": ingest.slug,
                            "layout": layout,
                            "campaign": campaign.to_dict() if campaign else None,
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
                        ready = "1 clip is ready" if len(picks) == 1 else f"{len(picks)} clips are ready"
                        state.notifier.add("clip", ready, f"From {ingest.video_path.name}.")
                    except Exception as exc:
                        state.update_job(job_id, "error", str(exc))
                        state.notifier.add("clip", "Rendering failed", str(exc)[:300])

                threading.Thread(target=_run_render, daemon=True).start()
                self._send_json(202, {"job_id": job_id})
                return

            self._send_json(404, {"error": "Not found"})

    return Handler


def start_studio(root: Path, port: int = 8787, open_browser: bool = True) -> None:
    """Start the Studio on 127.0.0.1. Phones can only connect after "Use on your phone" is pressed."""
    state = StudioState(root)
    url = f"http://127.0.0.1:{port}"
    try:
        server = StudioServer(("127.0.0.1", port), _make_handler(state))
    except OSError:
        print(f"Port {port} is busy, so the Studio is probably already running: {url}")
        if open_browser:
            webbrowser.open(url)
        return
    print(f"Clipping Engine Studio running at {url}")
    print(f"Drop raw approved MP4s into: {state.inbox_dir}")
    print("Press Ctrl+C to stop.")
    threading.Thread(target=state.board.keep_fresh, daemon=True).start()
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStudio stopped.")
    finally:
        server.server_close()
