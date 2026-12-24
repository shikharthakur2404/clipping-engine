"""Local zero-dependency Web Studio for clipping-engine (http://127.0.0.1:8787)."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

from clipping_engine.board import SITE, Board
from clipping_engine.brand import CORNERS, PLAIN, Brand, fonts, load_brands, save_brand
from clipping_engine.channels import WATCH, ChannelWatch, find_channel
from clipping_engine.compliance import (
    Campaign,
    audit_rendered_clip,
    clip_limits,
    find_campaign,
    post_caption,
)
from clipping_engine.feedback import load_hook_weights
from clipping_engine.helper import DEFAULT_CLIPS, amount, reply, todo
from clipping_engine.hooks import select_clips
from clipping_engine.ingest import ingest_source, is_url, probe_video, read_link, slugify
from clipping_engine.ledger import PLATFORMS, Ledger, check_post, same_moment
from clipping_engine.models import ClipCandidate, TranscriptSegment
from clipping_engine.notify import Notifier
from clipping_engine.overlays import has_pillow, preview_banner, render_style_preview
from clipping_engine.render import LAYOUTS, has_videotoolbox, render_clip
from clipping_engine.review import build_review
from clipping_engine.scenes import detect_scene_cuts
from clipping_engine.tracking import face_backend
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video

MAX_TRIM_SEC = 3.0
MAX_BODY = 16_000_000  # room for a logo and a font file
WRONG_KEY_WAIT_SEC = 1.0
INBOX_CHECK_SEC = 10.0
RESULT_DAYS = 3  # views need a few days before they say anything
MAX_AUTO_SEC = 4 * 3600  # a day-long stream would fill the disk while nobody is watching
RECENT_KITS = 20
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
    "auto_clips": False,
    "campaign": "",
    "client": "",
    "ad_label": "#ad",
    "board_rate": "1",
    "board_platform": "",
    "board_sort": "room",
}
RENDER_OPTIONS = (
    "jump_cuts",
    "burn_captions",
    "opening_punch",
    "punch_zoom",
    "progress_bar",
    "vignette",
    "prefer_hw",
)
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
.on-page .guide, .on-page main > section:not(.page) { display: none; }
.page h3 { margin: 26px 0 10px; font-size: 1.15rem; }
.page label { max-width: 520px; }
.page > p + label { margin-top: 14px; }
.page .button { margin-top: 18px; }
input[type="color"] { width: 100%; height: 44px; margin-top: 4px; padding: 3px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-2); }
input[type="file"] { display: block; width: 100%; min-height: 44px; margin-top: 4px; font: inherit; font-weight: 400; }
::placeholder { color: var(--muted); opacity: 1; } /* the browser's own grey is too faint */
::file-selector-button { min-height: 44px; margin-right: 12px; padding: 0 14px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-2); color: inherit; font: inherit; font-weight: 700; cursor: pointer; }
#client-preview { display: block; width: 220px; max-width: 100%; margin-top: 16px; border-radius: 10px; }
.check { display: grid; gap: 4px; margin: 0; padding: 0 !important; list-style: none; }
.posts { margin: 16px 0 0; padding: 0; list-style: none; }
.posts li > button { margin: 12px 8px 0 0; }
.todo { margin: 0 0 16px; padding: 0; list-style: none; }
.todo li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 14px; padding: 10px 0; border-bottom: 1px solid var(--border); }
.todo span { flex: 1 1 200px; overflow-wrap: anywhere; }
#ask { display: flex; flex-wrap: wrap; align-items: end; gap: 10px; }
#ask label { flex: 1 1 240px; }
#said { margin-top: 14px; }
#said .said { white-space: pre-line; overflow-wrap: anywhere; }
#said .tools { justify-content: flex-start; margin-top: 12px; }
.posts li { padding: 14px 0; border-top: 1px solid var(--border); }
.big { font-size: 1.3rem; }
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
  .tools span:not(#bell-count) { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .tools > * { min-width: 48px; padding: 0 12px; }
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
  <symbol id="i-chart" viewBox="0 0 24 24"><path d="M4 20h16M7 16v-5M12 16V6M17 16v-8"/></symbol>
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
    <button id="bell" class="quiet" type="button"><svg class="icon" aria-hidden="true"><use href="#i-bell"></use></svg><span>Alerts</span> <span id="bell-count"></span></button>
    <a class="button quiet" href="#results"><svg class="icon" aria-hidden="true"><use href="#i-chart"></use></svg><span>Results</span></a>
    <a id="gear" class="button quiet" href="#settings"><svg class="icon" aria-hidden="true"><use href="#i-gear"></use></svg><span>Settings</span></a>
    <button id="phone-open" class="quiet" type="button" hidden><svg class="icon" aria-hidden="true"><use href="#i-phone"></use></svg><span>Use on your phone</span></button>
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
  <section id="helper" aria-labelledby="helper-title">
    <h2 id="helper-title">Helper</h2>
    <ul id="todo" class="todo"></ul>
    <form id="ask">
      <label for="question">Ask me, or tell me what to do
        <input id="question" type="text" maxlength="500" enterkeyhint="send" autocomplete="off" placeholder="Paste a video link, or type: make 3 clips" />
      </label>
      <button type="submit"><svg class="icon" aria-hidden="true"><use href="#i-next"></use></svg>Send</button>
    </form>
    <div id="said" role="status">
      <div class="tools">
        <button class="quiet" type="button" data-ask="Best campaigns">Best campaigns</button>
        <button class="quiet" type="button" data-ask="How do I earn money?">How do I earn money?</button>
        <button class="quiet" type="button" data-ask="Where do I post?">Where do I post?</button>
      </div>
    </div>
  </section>

  <section id="phone" hidden aria-labelledby="phone-title">
    <h2 id="phone-title">Use on your phone</h2>
    <p>Connect your iPhone or Android phone to the same Wi-Fi, then open this link on it:</p>
    <div class="phone-link">
      <a id="phone-url" target="_blank" rel="noopener"></a>
      <button id="phone-copy" class="quiet" type="button"><svg class="icon" aria-hidden="true"><use href="#i-copy"></use></svg>Copy link</button>
      <button id="phone-off" class="quiet" type="button">Turn off phone access</button>
    </div>
    <p class="small">Keep this computer on, because it does the rendering. If the page does not load, allow Python when the firewall asks. Anyone with this link can use the Studio until you turn it off or close the Studio. The connection is not encrypted, so use it only on a Wi-Fi you trust.</p>
  </section>

  <section id="alerts" hidden aria-labelledby="alerts-title">
    <h2 id="alerts-title">Alerts</h2>
    <label for="alert-filter">Show<select id="alert-filter"></select></label>
    <ol id="alert-list" class="alerts"></ol>
    <p><a href="#settings">Choose your alerts in Settings</a></p>
  </section>

  <section id="results" class="page" hidden aria-labelledby="results-title">
    <h2 id="results-title">Results</h2>
    <p id="totals" class="big"></p>
    <p class="small">Press "I posted it" on a clip and it shows up here. Add its numbers after a few days, and the Studio learns which hooks earn.</p>
    <ol id="posts" class="posts"></ol>
    <h3>What works for you</h3>
    <ul id="learned"></ul>
    <a class="button" href="#paid">Done</a>
  </section>

  <section id="settings" class="page" hidden aria-labelledby="settings-title">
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

    <h3>Automatic clips</h3>
    <div class="checks"><label><input type="checkbox" data-setting="auto_clips" /> Make clips from every new video in the inbox folder</label></div>
    <p class="small">It uses the campaign, client and clip style you picked last, and an alert tells you when the clips are ready. Nothing is posted for you.</p>

    <h3>Your posts</h3>
    <label for="ad-label">Every campaign post starts with this ad label
      <select id="ad-label" data-setting="ad_label"><option value="#ad">#ad, for posts in English</option><option value="Anzeige #ad">Anzeige #ad, for posts in German</option></select>
    </label>

    <h3>Clients</h3>
    <p class="small">Save a client's logo, colors and font once, then pick the client when you render. Client files stay on this computer and are never uploaded with the project.</p>
    <label for="client-pick">Client<select id="client-pick"></select></label>
    <div class="fields">
      <label for="client-name">Name<input id="client-name" type="text" maxlength="60" /></label>
      <label for="client-highlight">Highlight color<input id="client-highlight" type="color" /></label>
      <label for="client-box">Banner color<input id="client-box" type="color" /></label>
      <label for="client-edge">Banner border<input id="client-edge" type="color" /></label>
      <label for="client-font">Font<select id="client-font"></select></label>
      <label for="client-font-file">Or their own font (.ttf, .otf)<input id="client-font-file" type="file" accept=".ttf,.otf" /></label>
      <label for="client-logo">Logo<input id="client-logo" type="file" accept="image/*" /></label>
      <label for="client-corner">Logo position<select id="client-corner"></select></label>
      <label for="client-never">Never clip these words<textarea id="client-never" rows="2" placeholder="Separated by commas, like: lawsuit, politics"></textarea></label>
      <label for="client-channel">YouTube channel<input id="client-channel" type="text" maxlength="200" inputmode="url" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="https://www.youtube.com/@name" /></label>
      <label for="client-count">Clips per video<input id="client-count" type="number" min="1" max="10" /></label>
    </div>
    <p class="small">With a channel, every new video becomes clips and a review page by itself while the Studio is open. YouTube's terms do not allow downloads without its permission, even for clients. The safe way is to have them send you the file and put it in their folder, which works the same.</p>
    <button id="client-save" class="button" type="button">Save client</button>
    <p id="client-hint" class="small note" role="status"></p>
    <p id="client-watch" class="small path"></p>
    <button id="client-newest" class="quiet" type="button" hidden>Make clips from the newest video now</button>
    <img id="client-preview" alt="How this client's clips look" hidden />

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
      <label for="campaign">Campaign<select id="campaign" data-setting="campaign"></select></label>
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
    <label for="client">Client<select id="client" data-setting="client"></select></label>
    <p id="style-now" class="small note"></p>
    <button id="go" type="button"></button>
  </section>

  <section id="save" hidden aria-labelledby="save-title">
    <h2 id="save-title">Post</h2>
    <label id="kits-label" for="kits" hidden>Clips from<select id="kits"></select></label>
    <p id="kit-note" class="small warn" hidden></p>
    <div class="checks"><button id="review" class="quiet" type="button">Get a review page to send to a client</button></div>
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
const ALERT_ICONS = { campaign: "paid", budget: "warn", clip: "render", deadline: "clock", result: "chart" };
const HOOK_NAMES = {
  contrarian_hook: "Bold claim", action_hook: "Tells you what to do", value_number: "Money or percent",
  high_arousal: "Strong word", open_question: "Question", numeric_anchor: "A number", tight_opener: "Quick start",
  high_pacing: "Fast talking", dynamic_cuts: "Many cuts", sweet_spot_len: "Good length", audio_spike: "Loud moment",
  weak_opener_penalty: "Slow start", ollama_rerank: "Picked by local AI",
  no_transcript_fallback: "No subtitles",
};
const hookName = (tag) => HOOK_NAMES[tag] || tag;
let info = { campaigns: [], clients: {} };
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
  if (!res.ok) throw new Error((data.error || "Request failed").replace(/^Invalid request: (.)/, (_, first) => first.toUpperCase()));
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
  [$("find"), $("go"), ...all("#helper button")].forEach((button) => { button.disabled = on; });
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
          <input class="banner" type="text" maxlength="120" value="${esc(c.hook_text ? c.suggested_title : "")}" />
        </label>
        <div class="trims">
          <label>Start <output></output>
            <input class="trim-start" type="range" step="0.1" value="0" min="${-Math.floor(Math.min(3, c.start) * 10) / 10}" max="3" />
          </label>
          <label>End <output></output>
            <input class="trim-end" type="range" step="0.1" value="0" min="-3" max="${Math.max(0, Math.min(3, videoLength - c.end))}" />
          </label>
        </div>
        <p class="tags small">${c.reasons.map((r) => `<span>${esc(hookName(r))}</span>`).join("")}</p>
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
  const logo = (info.clients[$("client").value] || {}).logo;
  banner.hidden = !text && !logo;
  if (!banner.hidden) banner.src = `/api/banner?client=${encodeURIComponent($("client").value)}&text=${encodeURIComponent(text)}`;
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
      <article class="clip" data-path="${esc(item.video_path)}">
        <video controls playsinline preload="metadata" src="${esc(url)}#t=0.1"></video>
        <h3>${esc(item.suggested_title)}</h3>
        <p class="with-icon small ${report.passed ? "" : "warn"}">${icon(report.passed ? "done" : "warn")}<span>${item.duration} s. ${report.passed ? "All checks passed." : "Fix first: " + esc(failed.map((f) => `${f.name} ${f.detail}`).join(", "))}</span></p>
        <a class="button" href="${esc(url)}&amp;download=1" download>${icon("save")}Save clip</a>
        <label>Where will you post it?<select class="where">${info.platforms.map((name) => `<option ${name === (info.settings.board_platform || "TikTok") ? "selected" : ""}>${name}</option>`).join("")}</select></label>
        <label>Post text<textarea class="text" rows="4">${esc(item.post_caption || item.suggested_title)}</textarea></label>
        <ul class="check small" role="status"></ul>
        <button class="quiet copy" type="button">${icon("copy")}Copy post text</button>
        <button class="quiet posted" type="button">${icon("clock")}I posted it</button>
        <details><summary>Before you post</summary>
          <ul class="small">${report.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
          <p class="small path">${esc(item.video_path)}</p>
        </details>
      </article>
    `;
  }).join("");
  // Browsers only allow clipboard access on this computer or over https; the text stays selectable.
  if (!navigator.clipboard) all(".copy").forEach((b) => b.remove());
  all(".clip").forEach(checkClip);
}

async function checkClip(card) {
  const list = card.querySelector(".check");
  try {
    const { lines } = await api("/api/check", { path: card.dataset.path, platform: card.querySelector(".where").value, text: card.querySelector(".text").value });
    // Problems first, because those cost money.
    lines.sort((a, b) => a.ok - b.ok);
    list.innerHTML = lines.map((line) => `<li class="with-icon ${line.ok ? "" : "warn"}">${icon(line.ok ? "done" : "warn")}<span>${esc(line.text)}</span></li>`).join("");
  } catch (err) {
    list.innerHTML = `<li class="warn">${esc(err.message)}</li>`;
  }
}
$("clips").addEventListener("input", (event) => {
  const card = event.target.closest(".clip");
  if (!event.target.matches(".where, .text")) return;
  if (event.target.matches(".where")) {
    const posted = card.querySelector(".posted");
    posted.disabled = false;
    posted.innerHTML = icon("clock") + "I posted it";
  }
  clearTimeout(card.timer);
  card.timer = setTimeout(() => checkClip(card), 300);
});
$("review").addEventListener("click", () => getReview($("kits").value));

$("clips").addEventListener("click", async (event) => {
  const posted = event.target.closest(".posted");
  if (posted) {
    const card = posted.closest(".clip");
    posted.disabled = true; // a double tap must not count as two posts
    try {
      const { submit_by: until } = await api("/api/posted", { path: card.dataset.path, platform: card.querySelector(".where").value });
      if (until) {
        const time = new Date(until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        posted.innerHTML = icon("clock") + `Submit the link by ${time}`;
        guide("save", `Now paste the post's link on the campaign page, by ${time}. Content Rewards refuses posts older than 30 minutes.`);
      } else {
        posted.innerHTML = icon("done") + "Posted";
        guide("save", "Saved. In a few days, add its views under Results.");
      }
      loadTodo();
    } catch (err) {
      posted.disabled = false;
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

async function finished(result) {
  await refresh();
  await showKit("");
  const fallback = $("layout").value === "auto_speaker" && result.rendered.some((r) => r.layout !== "auto_speaker");
  const client = info.clients[(info.kits[0] || {}).client];
  guide("save", (client
    ? `Watch the clips, then get the review page and send it to ${client.name}.`
    : info.on_phone
    ? "Press Save clip, then post it. On an iPhone, open the download and choose Share, then Save Video."
    : "Watch each clip and press Save clip. After posting it, press I posted it.")
    + (fallback ? " Some clips had no face to follow, so they use the center crop." : ""));
  $("save").scrollIntoView();
}

$("go").addEventListener("click", async () => {
  const rows = all(".hook").filter((row) => row.querySelector(".pick").checked);
  if (!rows.length) return guide("pick", "Tick at least one hook first.", "warn");
  const request = { session_id: session, layout: $("layout").value, client: $("client").value, ranks: [], banners: {}, trims: {} };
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
    follow(job.job_id, "render", (result) => finished(result));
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
$("phone-off").addEventListener("click", async () => {
  await api("/api/phone", { off: true });
  $("phone").hidden = true;
  guide("paid", "Phone access is off. The old link no longer works.", "done");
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

function offerCard(o) {
  const mine = info.campaigns.some((c) => c.url === o.url);
  return `
    <li class="offer">
      <div>
        <h3>${esc(o.name)}</h3>
        <p>${payText(o)}</p>
        <p class="small">${o.left_usd == null ? "Shared" : `${money(o.left_usd)} of ${money(o.budget_usd)} left, shared`} by ${o.clippers === 1 ? "1 clipper" : `${o.clippers.toLocaleString("en-US")} clippers`} so far.</p>
        <p class="small">${ageInDays(o.age) <= 2 ? `<span class="new">New</span> ` : ""}${esc(o.platforms.join(", "))}</p>
        ${o.by_country ? `<p class="small warn with-icon">${icon("warn")}<span>Pays only for viewers in some countries. Check yours first.</span></p>` : ""}
        ${o.gambling ? `<p class="small warn with-icon">${icon("warn")}<span>May be gambling. Advertising that can be illegal, for example in Germany.</span></p>` : ""}
      </div>
      <div class="actions">
        <a class="button quiet" href="${esc(o.url)}" target="_blank" rel="noopener">Open campaign</a>
        ${mine ? `<button type="button" disabled>In your list</button>` : `<button class="use" type="button" data-id="${esc(o.id)}">Use it</button>`}
      </div>
    </li>`;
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
  $("offers").innerHTML = (showAll ? list : list.slice(0, 8)).map(offerCard).join("");
  $("more").hidden = showAll || list.length <= 8;
  $("more").textContent = `Show all ${list.length}`;
}

async function loadBoard() {
  try { board = await api("/api/board"); } catch (err) { return; }
  drawBoard();
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest(".use");
  if (!button) return;
  button.disabled = true;
  try {
    await api("/api/board/use", { id: button.dataset.id });
    await refresh();
    drawBoard();
    button.textContent = "In your list";
    guide("add", "Saved to your campaigns. Open the campaign page to join it and get its video and rules, then add that video here.");
    $("add").scrollIntoView();
  } catch (err) {
    button.disabled = false;
    guide("paid", err.message, "warn");
  }
});

// Helper
function helperButton(b) {
  if (b.url) return `<a class="button quiet" href="${esc(b.url)}" target="_blank" rel="noopener">${esc(b.label)}</a>`;
  if (b.go) return `<a class="button quiet" href="${esc(b.go)}">${esc(b.label)}</a>`;
  if (b.kit != null) return `<button class="quiet" type="button" data-kit="${esc(b.kit)}">${esc(b.label)}</button>`;
  if (b.review) return `<button class="quiet" type="button" data-review="${esc(b.review)}">${esc(b.label)}</button>`;
  return `<button class="quiet" type="button" data-ask="${esc(b.ask)}">${esc(b.label)}</button>`;
}
const stepList = (steps) => steps.map((step) => `<li><span>${esc(step.say)}</span>${step.buttons.map(helperButton).join("")}</li>`).join("");

let shownTodo = "";
async function loadTodo() {
  let list;
  try { list = stepList((await api("/api/helper")).todo); } catch (err) { return; }
  if (list !== shownTodo) $("todo").innerHTML = shownTodo = list; // redrawing would take the focus from a button
}

let asked = 0;
async function ask(text) {
  const mine = ++asked;
  $("said").innerHTML = `<p class="with-icon wait">${icon("wait")}<span>One moment...</span></p>`;
  let answer;
  try {
    answer = await api("/api/helper", { text });
  } catch (err) {
    answer = { say: err.message };
  }
  if (mine !== asked) return; // a newer question is already on its way
  $("said").innerHTML = `<p class="small">You: ${esc(text)}</p><p class="said">${esc(answer.say)}</p>` +
    (answer.steps ? `<ul class="todo">${stepList(answer.steps)}</ul>` : "") +
    (answer.offers ? `<ul class="offers">${answer.offers.map(offerCard).join("")}</ul>` : "") +
    (answer.buttons ? `<div class="tools">${answer.buttons.map(helperButton).join("")}</div>` : "");
  if (!answer.job_id) return;
  busy(true);
  guide("add", "Getting the video...", "wait");
  follow(answer.job_id, "render", (result) => finished(result));
}
$("ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("question").value.trim();
  if (!text) return;
  $("question").value = "";
  ask(text);
});
$("helper").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-ask], [data-kit], [data-review], a[href='#save']");
  if (!button) return;
  if (button.dataset.ask) return ask(button.dataset.ask);
  if (button.dataset.review) return getReview(button.dataset.review);
  event.preventDefault();
  await refresh(); // clips made by itself, or from the phone, are not on this page yet
  await showKit(button.dataset.kit);
  $("save").scrollIntoView();
});

// Without a name, show the newest clips.
async function showKit(slug) {
  const name = slug || (info.kits[0] || {}).slug;
  if (!name) return;
  try {
    const kit = await api("/api/kit?slug=" + encodeURIComponent(name));
    $("kits").value = name;
    $("kit-note").hidden = !kit.note;
    $("kit-note").textContent = kit.note;
    showClips(kit.clips);
  } catch (err) {
    guide("save", err.message, "warn");
  }
}
$("kits").addEventListener("change", () => showKit($("kits").value));

async function getReview(slug) {
  try {
    const { path } = await api("/api/review", { slug });
    location.href = `/api/video?path=${encodeURIComponent(path)}&download=1`;
    guide("save", "Your review page is downloading. Send the zip to your client. On a computer, they unzip it, open index.html, and send you their answer.");
    loadTodo();
  } catch (err) {
    guide("save", err.message, "warn");
  }
}

// Load everything again and keep the user's choices.
async function refresh() {
  await loadInfo();
  drawSettings();
  loadTodo();
}

// Every control with data-setting is remembered by the Studio.
function drawSettings() {
  all("[data-setting]").forEach((field) => {
    const value = info.settings[field.dataset.setting];
    if (field.type === "checkbox") field.checked = value;
    else field.value = value;
    if (field.selectedIndex === -1) field.value = ""; // a campaign or client that is gone
  });
  showBrief();
  document.documentElement.dataset.look = info.settings.look;
  const never = (info.clients[info.settings.client] || {}).never;
  const on = all("#style label:not([hidden])").filter((label) => label.querySelector("input").checked).map((label) => label.textContent.trim());
  $("style-now").innerHTML = `Style: ${esc(on.join(", ") || "plain")}. <a href="#settings">Change it in Settings</a>${never ? `<br />This client never wants: ${esc(never)}` : ""}`;
  all(".hook").forEach(preview);
}
document.addEventListener("change", async (event) => {
  const field = event.target;
  if (!field.dataset.setting) return;
  const value = field.type === "checkbox" ? field.checked : field.type === "number" ? Math.max(1, Math.min(15, Math.round(Number(field.value)) || 5)) : field.value;
  try { info.settings = await api("/api/settings", { [field.dataset.setting]: value }); } catch (err) { /* keep the choice for this visit */ }
  drawSettings();
});
// Real addresses (#settings, #results), so the phone's back button leaves the page.
function route() {
  const open = ["settings", "results"].find((name) => location.hash === "#" + name);
  document.body.classList.toggle("on-page", Boolean(open));
  ["settings", "results"].forEach((name) => { $(name).hidden = name !== open; });
  if (open === "settings") { drawAlertSettings(); drawClient(); }
  if (open === "results") loadResults();
  if (open) scrollTo(0, 0);
}

// Clients
function drawClientLists() {
  const names = Object.entries(info.clients).map(([slug, c]) => `<option value="${esc(slug)}">${esc(c.name)}</option>`).join("");
  $("client").innerHTML = `<option value="">No client, my own style</option>` + names;
  const now = $("client-pick").value;
  $("client-pick").innerHTML = `<option value="">New client</option>` + names;
  $("client-pick").value = info.clients[now] ? now : "";
  $("client-corner").innerHTML = Object.entries(info.corners).map(([id, name]) => `<option value="${id}">${esc(name)}</option>`).join("");
}
function drawClient() {
  const slug = $("client-pick").value;
  const c = info.clients[slug] || { name: "", highlight: "#facc15", box: "#0c1222", edge: "#38bdf8", font: "", corner: "top-left", never: "", channel: "", per_video: 5 };
  ["name", "highlight", "box", "edge", "corner", "never"].forEach((field) => { $("client-" + field).value = c[field]; });
  $("client-font").innerHTML = [["", "Studio default"], ...info.fonts.map((f) => [f, f]), ...(c.own_font ? [[c.font, "Their own font"]] : [])].map(([value, name]) => `<option value="${esc(value)}">${esc(name)}</option>`).join("");
  $("client-font").value = c.font;
  $("client-logo").value = $("client-font-file").value = "";
  $("client-channel").value = c.channel;
  $("client-count").value = c.per_video;
  const day = (when) => new Date(when).toLocaleDateString([], { dateStyle: "medium" });
  const newest = c.watch && c.watch.newest;
  $("client-newest").hidden = !newest;
  $("client-watch").textContent = !slug ? "" : [
    c.channel && !c.watch && "The channel is checked in a moment.",
    c.watch && `Watching the channel, last checked ${new Date(c.watch.checked * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}.`,
    newest && `Newest video: ${newest.title}, ${day(newest.published)}.`,
    `Folder for their files: ${c.folder}`,
  ].filter(Boolean).join(" ");
  $("client-preview").hidden = !slug;
  if (slug) $("client-preview").src = `/api/client/preview?client=${encodeURIComponent(slug)}&v=${Date.now()}`;
}
const readFile = (input) => new Promise((done, fail) => {
  if (!input.files.length) return done("");
  if (input.files[0].size > 5e6) return fail(new Error("That file is over 5 MB. Choose a smaller one."));
  const reader = new FileReader();
  reader.onload = () => done(reader.result);
  reader.onerror = () => fail(new Error("That file could not be read."));
  reader.readAsDataURL(input.files[0]);
});
$("client-pick").addEventListener("change", () => { $("client-hint").textContent = ""; drawClient(); });
$("client-save").addEventListener("click", async () => {
  try {
    const form = { logo_file: await readFile($("client-logo")), font_file: await readFile($("client-font-file")) };
    ["name", "highlight", "box", "edge", "font", "corner", "never", "channel"].forEach((field) => { form[field] = $("client-" + field).value; });
    form.per_video = Math.round(Number($("client-count").value)) || 5;
    if (form.channel) $("client-hint").textContent = "Looking up the channel...";
    const { client } = await api("/api/client", form);
    await refresh();
    $("client-pick").value = client;
    drawClient();
    $("client-hint").textContent = form.channel ? "Saved. New videos on the channel become clips by themselves." : "Saved. Pick this client in the Render step.";
  } catch (err) {
    $("client-hint").textContent = err.message;
  }
});

$("client-newest").addEventListener("click", async () => {
  try {
    const job = await api("/api/client/newest", { client: $("client-pick").value });
    location.hash = "helper";
    busy(true);
    follow(job.job_id, "render", (result) => finished(result));
  } catch (err) {
    $("client-hint").textContent = err.message;
  }
});

// Results
async function loadResults(answer) {
  const r = answer || await api("/api/results");
  $("totals").textContent = r.clips ? `$${r.earned.toFixed(2)} from ${r.clips} ${r.clips === 1 ? "clip" : "clips"}, $${r.per_clip.toFixed(2)} each. ${r.views.toLocaleString("en-US")} views.` : "No results yet.";
  $("posts").innerHTML = r.posts.map((p) => `
    <li data-id="${esc(p.id)}">
      <strong>${esc(p.title)}</strong>
      <p class="small">${esc(p.platform)}, ${esc(new Date(p.at * 1000).toLocaleDateString([], { dateStyle: "medium" }))}${p.campaign ? ", " + esc(p.campaign) : ""}${p.views == null ? `. <span class="new">Add its numbers</span>` : ""}</p>
      <div class="fields">
        <label>Views<input class="r-views" type="number" min="0" step="1" inputmode="numeric" value="${p.views ?? ""}" /></label>
        <label>Earned in $<input class="r-paid" type="number" min="0" step="0.01" inputmode="decimal" value="${p.payout_usd ?? ""}" /></label>
        <label>Link to the post<input class="r-link" type="text" inputmode="url" value="${esc(p.post_url)}" /></label>
      </div>
      <button class="quiet r-save" type="button">Save</button>${p.views == null ? `<button class="quiet r-remove" type="button">Not posted, remove it</button>` : ""}
    </li>`).join("");
  $("learned").innerHTML = r.hooks.map((h) => `<li>${esc(hookName(h.tag))}: ${h.clips} clips, ${Math.round(h.avg_views).toLocaleString("en-US")} views on average, $${h.payout_usd.toFixed(2)} earned. ${h.weight === 1 ? "No change yet." : h.weight > 1 ? `Now counts ${Math.round((h.weight - 1) * 100)}% more.` : `Now counts ${Math.round((1 - h.weight) * 100)}% less.`}</li>`).join("") || "<li>Nothing yet. A hook needs at least 3 clips with results.</li>";
}
$("posts").addEventListener("click", async (event) => {
  const remove = event.target.matches(".r-remove");
  if (!remove && !event.target.matches(".r-save")) return;
  const row = event.target.closest("li");
  const field = (name) => row.querySelector(".r-" + name).value;
  try {
    if (remove) {
      await loadResults(await api("/api/results", { id: row.dataset.id, remove: true }));
      all(".clip").forEach(checkClip);
      return loadTodo();
    }
    const answer = await api("/api/results", { id: row.dataset.id, views: Math.round(Number(field("views")) || 0), payout_usd: Number(field("paid")) || 0, post_url: field("link") });
    await loadResults(answer);
    document.querySelector(`#posts [data-id="${row.dataset.id}"] .r-save`).textContent = "Saved";
    loadTodo();
  } catch (err) {
    event.target.textContent = err.message;
  }
});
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
  if (location.hash) location.hash = "alerts";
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
  await Promise.all([refresh(), loadAlerts()]); // Settings shows both, also when it is opened first
  route();
  await Promise.all([showKit(""), loadBoard()]);
  setInterval(loadBoard, 60000);
  setInterval(() => { loadAlerts(); loadTodo(); }, 20000);
  // A phone that wakes up, or a laptop back online, should not wait for the next round.
  const again = () => { if (!document.hidden) { loadBoard(); loadAlerts(); loadTodo(); } };
  window.addEventListener("online", again);
  document.addEventListener("visibilitychange", again);
}

async function loadInfo() {
  info = await api("/api/info");
  $("inbox").innerHTML = `<option value="">${info.inbox_files.length ? "Choose a file" : "The inbox folder is empty"}</option>` +
    info.inbox_files.map((f) => `<option value="${esc(f.path)}">${esc(f.name)} (${(f.bytes / 1048576).toFixed(1)} MB)</option>`).join("");
  $("campaign").innerHTML = `<option value="">${info.campaigns.length ? "No campaign" : "No campaign picked yet"}</option>` +
    info.campaigns.map((c) => {
      const facts = [c.cpm_usd && `$${c.cpm_usd} CPM`, c.pool_remaining_pct != null && `${c.pool_remaining_pct}% left`].filter(Boolean);
      return `<option value="${esc(c.name)}">${esc(c.name + (facts.length ? ` (${facts.join(", ")})` : ""))}</option>`;
    }).join("");
  drawClientLists();
  const kit = $("kits").value;
  $("kits").innerHTML = info.kits.map((k) => `<option value="${esc(k.slug)}">${esc((k.title || k.slug) + (info.clients[k.client] ? ` (${info.clients[k.client].name})` : ""))}</option>`).join("");
  if (info.kits.some((k) => k.slug === kit)) $("kits").value = kit;
  $("kits-label").hidden = info.kits.length < 2;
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


_SCRIPTS = " ".join(
    f"'sha256-{base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()}'"
    for code in re.findall(r"<script[^>]*>(.*?)</script>", _STUDIO_HTML, re.S)
)
# The page may run its own script and talk to this server, nothing else. So even a video title or
# campaign name that slips through the escaping cannot run code or send anything away.
_HEADERS = {
    "Content-Security-Policy": f"default-src 'none'; script-src {_SCRIPTS}; style-src 'unsafe-inline'; "
    "img-src 'self'; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}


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


def _acceptable(found: dict[str, Any], brand: Brand, count: int) -> tuple[list[ClipCandidate], str]:
    """Leave out clips in which something is said that the client never wants. Also returns a remark."""
    clips: list[ClipCandidate] = found["candidates"]
    if not found["segments"]:
        listen = " Listen for words this client does not want." if brand.never else ""
        return clips[:count], f"It has no subtitles, so the clips have no captions.{listen}"
    if not brand.never:
        return clips[:count], ""
    good, words = [], []
    for clip in clips:
        said = " ".join(s.text for s in found["segments"] if s.start < clip.end and s.end > clip.start)
        word = brand.unwanted(said)
        if word:
            words.append(word)
        else:
            good.append(replace(clip, rank=len(good) + 1))
    note = f"Left out {amount(len(words), 'moment')} about {', '.join(sorted(set(words)))}." if words else ""
    return good[:count], note


def _reminders(post: dict[str, Any], url: str) -> list[tuple[float, str, str, str, str]]:
    """Return the reminders for a new post: the campaign's deadline, then the results."""
    app, title = post["platform"], post["title"][:120]
    reminders = [
        (
            post["at"] + RESULT_DAYS * 86400,
            "result",
            f"How did it do on {app}? {title}",
            "Add its views and payout on the Results page.",
            "",
        )
    ]
    if post["campaign"]:
        late = "Paste the post's link on the campaign page. Late links are not accepted."
        soon = f"10 minutes left to submit your {app} link: {title}"
        reminders.insert(0, (post["at"] + 20 * 60, "deadline", soon, late, url))
    return reminders


def _client_slug(client: str, file: Path) -> str:
    """Name the output folder of a client's file. With the date, because names like final.mp4 come again."""
    day = time.strftime("%y%m%d", time.localtime(file.stat().st_mtime))
    return slugify(f"{slugify(client, 14)}-{slugify(file.stem, 20)}-{day}")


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
    guessing = threading.Lock()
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
        self.one_video = threading.Lock()  # two at once would not fit in 8 GB of memory
        self.inbox_sizes: dict[str, int] = {}
        self.auto_started: set[tuple[str, int]] = set()
        self.sessions: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.phone_server: Optional[StudioServer] = None
        self.notifier = Notifier(self.work_dir / "notifications.json")
        self.board = Board(self.root, self.notifier)
        self.ledger = Ledger(self.root)
        self.channels = ChannelWatch(self.work_dir / "channels.json")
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
                self.phone_server.access_key = secrets.token_hex(8)
                threading.Thread(target=self.phone_server.serve_forever, daemon=True).start()
            server = self.phone_server
        return f"http://{address}:{server.server_port}/?key={server.access_key}"

    def close_phone_access(self) -> None:
        """Sign every phone out. The next link gets a new key."""
        with self.lock:
            server, self.phone_server = self.phone_server, None
        if server is not None:
            server.shutdown()
            server.server_close()

    def find_clip(self, path: str) -> dict[str, Any]:
        """Return a rendered clip with its source and campaign, from the publish kit next to it."""
        target = Path(path)
        if path and self.is_allowed_video(target):
            kit = json.loads((target.parent / "publish_kit.json").read_text(encoding="utf-8"))
            for clip in kit["rendered_clips"]:
                if Path(clip["video_path"]).name == target.name:
                    campaign = (kit.get("campaign") or {}).get("name", "")
                    return {**clip, "source": kit["source"], "campaign": campaign}
        raise ValueError("that clip is no longer there, so render it again")

    def update_job(self, jid: str, status: str, message: str, result: Any = None) -> None:
        with self.lock:
            label = self.jobs.get(jid, {}).get("label", "")
            self.jobs[jid] = {"status": status, "message": message, "result": result, "label": label}

    def start_job(self, message: str, work: Callable[[Callable[[str], None]], Any], label: str = "") -> str:
        """Run ``work`` in the background and return the job's id. ``work`` gets a progress function.

        ``label`` names the video. With it, the helper shows the progress and a failure raises an alert.
        """
        jid = uuid.uuid4().hex[:10]
        with self.lock:
            self.jobs[jid] = {"status": "running", "message": message, "result": None, "label": label}

        def run() -> None:
            try:
                if self.one_video.locked():
                    self.update_job(jid, "running", "Waiting for another video to finish...")
                with self.one_video:
                    result = work(lambda text: self.update_job(jid, "running", text))
                self.update_job(jid, "done", "Done.", result)
            except Exception as exc:
                self.update_job(jid, "error", str(exc))
                if label:
                    reason = str(exc)[:300]  # may name folders, so the phone service does not get it
                    title = f"Could not make clips from {label}"
                    self.notifier.add("clip", title, reason, push="Open the Studio to see why.")

        threading.Thread(target=run, daemon=True).start()
        return jid

    def analyze(
        self,
        say: Callable[[str], None],
        source: str,
        campaign: Optional[Campaign],
        top_n: int,
        use_ollama: bool = False,
        slug: str = "",
    ) -> dict[str, Any]:
        """Find a video's best moments. Returns everything the render step needs."""
        min_sec, max_sec = clip_limits(campaign)
        say("Getting the video...")
        ingest = ingest_source(source, work_dir=self.work_dir)
        if slug:
            ingest = replace(ingest, slug=slug)
        meta = probe_video(ingest.video_path)
        cache = self.work_dir / f"{ingest.slug}.transcript.json"
        if cache.is_file() and cache.stat().st_mtime < ingest.video_path.stat().st_mtime:
            cache.unlink()  # from an older video with the same name
        segments: list[TranscriptSegment] = []
        if ingest.subtitle_path or has_mlx_whisper() or has_faster_whisper() or cache.is_file():
            say("Extracting transcript & timestamps...")
            segments = transcribe_video(
                video_path=ingest.video_path,
                subtitle_path=ingest.subtitle_path,
                cache_path=cache,
            )
        say("Detecting scene cuts & ranking hooks...")
        cuts = detect_scene_cuts(ingest.video_path)
        candidates = select_clips(
            ingest.video_path,
            meta,
            segments,
            cuts,
            top_n=top_n,
            min_clip_sec=min_sec,
            max_clip_sec=max_sec,
            hook_weights=load_hook_weights(self.data_dir / "hook_weights.json"),
            use_ollama=use_ollama,
        )
        return {
            "ingest": ingest,
            "meta": meta,
            "segments": segments,
            "candidates": candidates,
            "scene_cuts": cuts,
            "campaign": campaign,
            "limits": [min_sec, max_sec],
        }

    def render(
        self,
        say: Callable[[str], None],
        found: dict[str, Any],
        picks: list[ClipCandidate],
        layout: str,
        client: str,
        options: dict[str, bool],
        banners: Optional[dict[str, str]] = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Render the picked moments, write their publish kit and, for a client, the review page."""
        layout = layout if layout in LAYOUTS else "blur"
        ingest, meta, campaign = found["ingest"], found["meta"], found["campaign"]
        brand: Brand = load_brands(self.root).get(client, PLAIN)
        out_dir = self.output_dir / ingest.slug
        rendered_items = []
        for idx, cand in enumerate(picks, start=1):
            say(f"Rendering clip #{cand.rank} ({idx}/{len(picks)})...")
            banner_text = (banners or {}).get(str(cand.rank), cand.banner)
            clip = render_clip(
                source_video=ingest.video_path,
                candidate=cand,
                segments=found["segments"],
                output_dir=out_dir,
                layout=layout,
                has_audio=meta.has_audio,
                hook_banner_text=banner_text,
                scene_cuts=found["scene_cuts"],
                min_duration=(campaign.min_sec or 0.0) if campaign else 0.0,
                brand=brand,
                **options,
            )
            item = clip.to_dict()
            item["compliance"] = audit_rendered_clip(
                Path(clip.video_path), require_audio=meta.has_audio, campaign=campaign
            ).to_dict()
            if campaign is not None:
                title = banner_text or cand.suggested_title
                item["post_caption"] = post_caption(title, campaign, self.settings["ad_label"])
                item["campaign_url"] = campaign.url
            rendered_items.append(item)

        title = ingest.title or ingest.video_path.name
        kit = {
            "source": str(ingest.video_path),
            "title": title,
            "slug": ingest.slug,
            "layout": layout,
            "client": client if brand is not PLAIN else "",
            "note": note,
            "campaign": campaign.to_dict() if campaign else None,
            "rendered_clips": rendered_items,
        }
        text = json.dumps(kit, indent=2, ensure_ascii=False)
        (out_dir / "publish_kit.json").write_text(text, encoding="utf-8")
        (out_dir / "review.sent").unlink(missing_ok=True)
        clips, verb = amount(len(picks), "clip"), "is" if len(picks) == 1 else "are"
        if kit["client"]:
            build_review(rendered_items, brand, out_dir, title)
            body = f"From {title}. Watch before you send the review page. {note}".strip()
            self.notifier.add("clip", f"{clips} for {brand.name} {verb} ready", body)
        else:
            self.notifier.add("clip", f"{clips} {verb} ready", f"From {title}.")
        return {"rendered": rendered_items, "output_dir": str(out_dir), "source": str(ingest.video_path)}

    def whole_job(
        self,
        say: Callable[[str], None],
        source: str,
        count: int,
        campaign: Optional[Campaign],
        client: str,
        slug: str = "",
    ) -> dict[str, Any]:
        """Do everything for one video in the saved style: find the best moments, then render them."""
        style, brand = self.settings, load_brands(self.root).get(client, PLAIN)
        # Look for some more when the client may not want all of them.
        found = self.analyze(say, source, campaign, count + (5 if brand.never else 0), slug=slug)
        picks, note = _acceptable(found, brand, count)
        if not picks:
            low, high = found["limits"]
            raise ValueError(note or f"No clip of {low:g} to {high:g} s fits this video. Try a longer one.")
        options = {name: style[name] for name in RENDER_OPTIONS}
        return self.render(say, found, picks, style["layout"], client, options, note=note)

    def make_clips(self, source: str, count: int) -> str:
        """Start on a video with the campaign and client that were picked last."""

        def work(say: Callable[[str], None]) -> dict[str, Any]:
            name = self.settings["campaign"]
            campaign = find_campaign(self.board.campaigns(), name) if name else None
            return self.whole_job(say, source, count, campaign, self.settings["client"])

        return self.start_job("Getting the video...", work, source if is_url(source) else Path(source).name)

    def clip_client_file(self, client: str, path: str) -> str:
        """Start on a video file that a client sent."""
        brand, file = load_brands(self.root)[client], Path(path)

        def work(say: Callable[[str], None]) -> dict[str, Any]:
            return self.whole_job(say, path, brand.per_video, None, client, _client_slug(client, file))

        return self.start_job("Getting the video...", work, f"{file.name} for {brand.name}")

    def clip_channel_video(self, client: str, video: dict[str, str], patient: bool = True) -> str:
        """Start on a video from a client's channel.

        When ``patient``, the next checks try again after a failed download, and also while a stream
        is running or YouTube has not written the subtitles yet. Only the last failure raises an alert.
        """
        brand, link, watch = load_brands(self.root)[client], WATCH + video["id"], self.channels
        label = f"{video['title']} for {brand.name}"
        watch.queued.add(video["id"])

        def work(say: Callable[[str], None]) -> Optional[dict[str, Any]]:
            try:
                info = read_link(link)
                if patient and not info.finished:
                    watch.waiting[video["id"]] = f"{label}: not over yet, so I look again later."
                    return None
                can_listen = has_mlx_whisper() or has_faster_whisper()
                if patient and not info.subtitles and not can_listen and watch.subtitles_may_come(video):
                    watch.waiting[video["id"]] = f"{label}: waiting for YouTube to write the subtitles."
                    return None
                watch.waiting.pop(video["id"], None)
                if patient and info.seconds > MAX_AUTO_SEC:
                    raise ValueError("It is longer than 4 hours. To clip it anyway, paste its link into the helper.")
                result = self.whole_job(say, link, brand.per_video, None, client)
                watch.finish(client, video["id"])
                self._delete_old_downloads(client, Path(result["source"]).stem)
                return result
            except ValueError:  # trying again would not help
                watch.finish(client, video["id"])
                raise
            except Exception:
                if patient and not watch.give_up(client, video["id"]):
                    return None
                watch.finish(client, video["id"])
                raise
            finally:
                watch.queued.discard(video["id"])

        return self.start_job("Getting the video...", work, label)

    def _delete_old_downloads(self, client: str, newest: str) -> None:
        """Keep only the last videos of a channel, because a weekly podcast would fill the disk."""
        for old in self.channels.outdated_downloads(client, newest):
            for file in (self.work_dir / "downloads").glob(f"{old}.*"):
                file.unlink(missing_ok=True)

    def save_client(self, form: dict[str, Any]) -> Brand:
        """Create or change a client. A new channel is looked up on YouTube first."""
        old = load_brands(self.root).get(slugify(str(form.get("name", ""))), PLAIN)
        link = str(form.get("channel", old.channel)).strip()
        channel_id = old.channel_id
        if link != old.channel:
            channel_id = find_channel(link) if link else ""
        brand = save_brand(self.root, {**form, "channel": link, "channel_id": channel_id})
        (self.inbox_dir / brand.slug).mkdir(exist_ok=True)
        if channel_id and channel_id != old.channel_id:
            try:
                self.channels.start(brand.slug, channel_id)
            except OSError:
                pass  # the next check does it
        return brand

    def may_open(self, source: str) -> bool:
        """Say whether this is a real link or a listed inbox video. Phones may not open anything else."""
        return is_url(source) or source in {video["path"] for video in self.list_inbox()}

    def waiting_videos(self) -> list[dict[str, Any]]:
        """Return the inbox videos that have no clips yet, newest first."""
        return [v for v in self.list_inbox() if self._needs_clips(v["path"], slugify(Path(v["path"]).stem))]

    def _needs_clips(self, path: str, slug: str) -> bool:
        kit = self.output_dir / slug / "publish_kit.json"
        return not kit.is_file() or kit.stat().st_mtime < Path(path).stat().st_mtime

    def check_inbox(self) -> None:
        """Start on every new video file once its size has stopped growing, but only once.

        Files in a client's folder always start. The inbox itself has a switch in Settings.
        """
        found: list[tuple[dict[str, Any], str]] = []
        if self.settings["auto_clips"]:
            found += [(video, "") for video in self.waiting_videos()]
        for client in load_brands(self.root):
            for video in self.list_inbox(client):
                if self._needs_clips(video["path"], _client_slug(client, Path(video["path"]))):
                    found.append((video, client))
        for video, client in found:
            path, size = video["path"], video["bytes"]
            complete = self.inbox_sizes.get(path) == size
            self.inbox_sizes[path] = size
            if not complete or (path, size) in self.auto_started:
                continue
            self.auto_started.add((path, size))
            if client:
                self.clip_client_file(client, path)
            else:
                self.make_clips(path, DEFAULT_CLIPS)

    def check_channels(self) -> None:
        """Start on the new videos of every client's channel."""
        for client, brand in load_brands(self.root).items():
            if not brand.channel_id:
                continue
            try:
                for video in self.channels.new_videos(client, brand.channel_id):
                    self.clip_channel_video(client, video)
            except OSError:
                pass  # offline, or YouTube has a problem. Settings shows when it last worked.

    def keep_clipping(self) -> None:
        """Look for new videos forever, in the inbox folder and on the channels of clients."""
        while True:
            time.sleep(INBOX_CHECK_SEC)
            try:
                self.check_inbox()
                self.check_channels()
            except Exception as exc:  # one bad file must not stop the next video
                print(f"Could not look for new videos: {exc}")

    def facts(self) -> dict[str, Any]:
        """Collect what the helper needs to know."""
        kits, brands, posts = self.recent_kits(), load_brands(self.root), self.ledger.posts
        latest = kits[0] if kits and not kits[0].get("client") else {}
        clips = [{**clip, "source": latest["source"]} for clip in latest.get("rendered_clips", [])]
        settled = time.time() - RESULT_DAYS * 86400
        with self.lock:
            busy = [job for job in self.jobs.values() if job["status"] == "running" and job["label"]]
        return {
            "inbox": self.list_inbox(),
            "waiting": self.waiting_videos(),
            "working": [
                *(f"Working on {job['label']}: {job['message']}" for job in busy),
                *self.channels.waiting.values(),
            ],
            "reviews": [
                {
                    "slug": kit["slug"],
                    "title": kit["title"],
                    "client": brands[kit["client"]].name,
                    "clips": len(kit["rendered_clips"]),
                    "note": kit["note"],
                }
                for kit in kits
                if kit.get("client") in brands and "title" in kit and not kit["sent"]
            ],
            "channels": [brand.name for brand in brands.values() if brand.channel_id],
            "unposted": sum(not any(same_moment(clip, post) for post in posts) for clip in clips),
            "unrated": sum(post["views"] is None and post["at"] < settled for post in posts),
            "results": self.ledger.view(),
            "offers": self.board.state["offers"],
            "mine": [campaign.to_dict() for campaign in self.board.campaigns()],
            "campaign": self.settings["campaign"],
            "min_rate": float(self.settings["board_rate"]),
        }

    def list_inbox(self, client: str = "") -> list[dict[str, Any]]:
        """Return the videos in the inbox folder, or in one client's folder there, newest first."""
        exts = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
        folder = self.inbox_dir / client
        if not folder.is_dir():
            return []
        out = []
        for path in sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.is_file() and path.suffix.lower() in exts:
                out.append(
                    {
                        "name": path.name,
                        "path": str(path),
                        "bytes": path.stat().st_size,
                    }
                )
        return out

    def recent_kits(self) -> list[dict[str, Any]]:
        """Return the newest publish kits, newest first. ``sent`` says if the client got the review page."""
        paths = sorted(self.output_dir.glob("*/publish_kit.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        kits = []
        for path in paths[:RECENT_KITS]:
            try:
                kit = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            kits.append({**kit, "slug": path.parent.name, "sent": (path.parent / "review.sent").is_file()})
        return kits

    def kit(self, slug: str) -> dict[str, Any]:
        """Return one publish kit. Raises ValueError for anything else than a folder in output/."""
        path = self.output_dir / slug / "publish_kit.json"
        if slug != slugify(slug) or not path.is_file():
            raise ValueError("those clips are no longer there, so make them again")
        return json.loads(path.read_text(encoding="utf-8"))

    def review_page(self, slug: str) -> Path:
        """Build the review page of one publish kit and note that the client gets it now."""
        kit, folder = self.kit(slug), self.output_dir / slug
        brand = load_brands(self.root).get(kit.get("client", ""), PLAIN)
        page = build_review(kit["rendered_clips"], brand, folder, kit.get("title", ""))
        (folder / "review.sent").touch()
        return page

    def is_allowed_video(self, target: Path) -> bool:
        """Say whether a file lies in the output folder."""
        # Compare the text first: on Windows, resolving //host/share contacts that computer and logs in.
        if not Path(os.path.abspath(target)).is_relative_to(self.output_dir):
            return False
        try:
            resolved = target.resolve()
            resolved.relative_to(self.output_dir)
            return resolved.is_file()
        except ValueError:
            return False


def _make_handler(state: StudioState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Studio"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def end_headers(self) -> None:
            for name, value in _HEADERS.items():
                self.send_header(name, value)
            super().end_headers()

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Cache-Control", "no-store")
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
            # A link or picture on another website sends no Origin, but the browser says where it is from.
            foreign = self.headers.get("Sec-Fetch-Site") == "cross-site"
            if foreign and urllib.parse.urlparse(self.path).path != "/":
                return False
            key = self.server.access_key
            if key is None:
                return host.split(":")[0] in {"127.0.0.1", "localhost"}
            # Only the first one counts. Otherwise one request could try 300,000 keys at once.
            cookies = self.headers.get("Cookie", "").split("; ")
            given = next((c for c in cookies if c.startswith("studio_key=")), "")
            if secrets.compare_digest(given.encode(), f"studio_key={key}".encode()):
                return True
            with self.server.guessing:
                time.sleep(WRONG_KEY_WAIT_SEC)
            return False

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            if length > MAX_BODY:
                raise ValueError("the files are too large, 10 MB is the limit")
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
                        "clients": {
                            slug: {
                                **vars(brand),
                                "own_font": bool(brand.font) and brand.font not in fonts(),
                                "folder": str(state.inbox_dir / slug),
                                "watch": state.channels.view(slug) if brand.channel_id else None,
                            }
                            for slug, brand in load_brands(state.root).items()
                        },
                        "fonts": list(fonts()),
                        "corners": CORNERS,
                        "platforms": PLATFORMS,
                        "on_phone": key is not None,
                        "videotoolbox": has_videotoolbox(),
                        "pillow": has_pillow(),
                        "face_finder": face_backend(),
                        "mlx_whisper": has_mlx_whisper(),
                        "faster_whisper": has_faster_whisper(),
                        "campaigns": [c.to_dict() for c in state.board.campaigns()],
                        "inbox_files": state.list_inbox(),
                        "kits": [
                            {name: kit.get(name, "") for name in ("slug", "title", "client")}
                            for kit in state.recent_kits()
                        ],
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

            if parsed.path == "/api/results":
                self._send_json(200, state.ledger.view())
                return

            if parsed.path == "/api/helper":
                self._send_json(200, {"todo": todo(state.facts())})
                return

            if parsed.path == "/api/kit":
                try:
                    kit = state.kit(query.get("slug", ""))
                except ValueError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, {"clips": kit["rendered_clips"], "note": kit.get("note", "")})
                return

            if parsed.path == "/api/client/preview":
                brand = load_brands(state.root).get(query.get("client", ""), PLAIN)
                self._send_bytes("image/png", render_style_preview(brand))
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
                brand = load_brands(state.root).get(query.get("client", ""), PLAIN)
                text = query.get("text", "").strip()
                if not has_pillow() or not (text or brand.logo):
                    self._send_json(404, {"error": "No banner: the text is empty or Pillow is missing"})
                    return
                self._send_bytes("image/png", preview_banner(text, brand))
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
            except PermissionError as exc:  # Excel locks a file it has open on Windows
                name = Path(str(exc.filename2 or exc.filename)).name
                self._send_json(409, {"error": f"Close {name} in Excel first, then try again."})
            except (TypeError, ValueError, AttributeError) as exc:
                self._send_json(400, {"error": f"Invalid request: {exc}"})

        def _post(self, path: str, body: dict[str, Any]) -> None:
            if path == "/api/phone":
                if body.get("off"):
                    state.close_phone_access()
                    self._send_json(200, {"url": ""})
                    return
                try:
                    self._send_json(200, {"url": state.open_phone_access(Handler)})
                except OSError as exc:
                    self._send_json(503, {"error": f"This computer is not on a network ({exc})."})
                return

            if path == "/api/board/use":
                name = state.board.use(str(body.get("id", "")))
                state.change_settings({"campaign": name})
                self._send_json(200, {"campaign": name})
                return

            if path == "/api/helper":
                answer = reply(str(body.get("text", ""))[:500], state.facts())
                wish = answer.pop("make", None)
                if wish:
                    if not state.may_open(wish["source"]):
                        raise ValueError("use a full link or a video from the inbox folder")
                    answer["job_id"] = state.make_clips(wish["source"], wish["count"])
                self._send_json(200, answer)
                return

            if path == "/api/settings":
                self._send_json(200, state.change_settings(body))
                return

            if path == "/api/notifications":
                state.notifier.change(body)
                self._send_json(200, state.notifier.view())
                return

            if path == "/api/client":
                if not has_pillow():
                    raise ValueError("Pillow is missing, see System check in Settings")
                try:
                    self._send_json(200, {"client": state.save_client(body).slug})
                except (RuntimeError, OSError) as exc:  # YouTube, the network or yt-dlp
                    self._send_json(502, {"error": f"The channel could not be looked up: {exc}"})
                return

            if path == "/api/client/newest":
                client = str(body.get("client", ""))
                newest = (state.channels.view(client) or {}).get("newest")
                if client not in load_brands(state.root) or not newest:
                    raise ValueError("this client has no channel with videos")
                self._send_json(202, {"job_id": state.clip_channel_video(client, newest, patient=False)})
                return

            if path == "/api/check":
                clip = state.find_clip(str(body.get("path", "")))
                campaign = next((c for c in state.board.campaigns() if c.name == clip["campaign"]), None)
                offers = state.board.state["offers"]
                offer = next((o for o in offers if campaign and o["url"] == campaign.url), None)
                lines = check_post(
                    clip,
                    str(body.get("platform", "")),
                    str(body.get("text", "")),
                    campaign,
                    offer,
                    state.ledger.posts,
                    german="Anzeige" in state.settings["ad_label"],
                )
                self._send_json(200, {"lines": lines})
                return

            if path == "/api/posted":
                clip = state.find_clip(str(body.get("path", "")))
                post = state.ledger.add(clip, str(body.get("platform", "")), clip["campaign"])
                for reminder in _reminders(post, str(clip.get("campaign_url") or "")):
                    state.notifier.remind(*reminder)
                self._send_json(200, {"submit_by": post["at"] + 30 * 60 if clip["campaign"] else None})
                return

            if path == "/api/results":
                post_id = str(body.get("id", ""))
                if body.get("remove"):
                    post = state.ledger.remove(post_id)
                    state.notifier.forget({title for _at, _kind, title, _body, _url in _reminders(post, "")})
                else:
                    link = str(body.get("post_url", "")).strip()[:500]
                    views, payout = int(body.get("views", 0)), float(body.get("payout_usd", 0))
                    state.ledger.save_result(post_id, link, views, payout)
                self._send_json(200, state.ledger.view())
                return

            if path == "/api/review":
                self._send_json(200, {"path": str(state.review_page(str(body.get("slug", ""))))})
                return

            if path == "/api/analyze":
                source = str(body.get("source", "")).strip()
                if not source:
                    self._send_json(400, {"error": "Source URL or file path required"})
                    return
                if self.server.access_key is not None and not state.may_open(source):
                    self._send_json(403, {"error": "From a phone, use a link or a file from the inbox folder."})
                    return
                top_n = max(1, min(15, int(body.get("top_n", 5))))
                use_ollama = bool(body.get("ollama", False))
                campaign = None
                if body.get("campaign"):
                    campaign = find_campaign(state.board.campaigns(), str(body["campaign"]))
                session_id = uuid.uuid4().hex[:10]

                def find(say: Callable[[str], None]) -> dict[str, Any]:
                    found = state.analyze(say, source, campaign, top_n, use_ollama)
                    with state.lock:
                        state.sessions[session_id] = found
                    return {
                        "candidates": [c.to_dict() for c in found["candidates"]],
                        "duration": found["meta"].duration,
                        "limits": found["limits"],
                    }

                job_id = state.start_job("Getting the video...", find)
                self._send_json(202, {"session_id": session_id, "job_id": job_id})
                return

            if path == "/api/render":
                with state.lock:
                    sess = state.sessions.get(str(body.get("session_id", "")))
                if sess is None:
                    self._send_json(404, {"error": "Session expired, analyze the video again"})
                    return
                selected_ranks = {int(r) for r in body.get("ranks", [])}
                banners: dict[str, str] = dict(body.get("banners", {}))
                trims: dict[str, dict[str, Any]] = dict(body.get("trims", {}))
                layout, client = str(body.get("layout", "")), str(body.get("client", ""))
                options = {name: bool(body.get(name, SETTINGS[name])) for name in RENDER_OPTIONS}
                picks = [
                    _trim(c, trims.get(str(c.rank), {}), sess["meta"].duration)
                    for c in sess["candidates"]
                    if c.rank in selected_ranks
                ]
                if not picks:
                    self._send_json(400, {"error": "No matching candidates selected"})
                    return
                job_id = state.start_job(
                    f"Rendering 0/{len(picks)} clips...",
                    lambda say: state.render(say, sess, picks, layout, client, options, banners),
                    label=sess["ingest"].title,
                )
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
    threading.Thread(target=state.keep_clipping, daemon=True).start()
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStudio stopped.")
    finally:
        server.server_close()
