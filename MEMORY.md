# Clipping Engine — Persistent Session Memory

> **Rule for all AI agents:** Read this file at the start of every session in `clipping-engine`. Update **Session Log**, **Active Campaigns**, and **Metrics Ledger** at the end of every session.

## 1. Mission & Financial Target
- **Project:** `clipping-engine` (Zero-Budget Automated Short-Form Clipping Pipeline)
- **Target:** **€5,000 / month gross** (**€2,500 each** — 50/50 split)
- **Starting Budget:** **€0 cash** on tech/engineering side (open-source stack + local machine). Any optional paid subscriptions/accounts funded strictly by Mád or out of earned revenue.
- **Time Commitment:** 6 hours/week each (Shikhar: Tech/Automation; Mád: Accounts, Campaigns, Daily Posting, Hook Polish).
- **Hard Guardrail:** No autonomous crypto/trading live money, no BaFin-regulated signal selling, no unapproved copyrighted scraping (approved campaign source footage only from Vyro / Whop / brief links).

## 2. Reverse-Engineered €5,000/Month Math (~$5,400 USD/mo)
| Tier / Niche | Avg CPM (per 1,000 eligible views) | Views Required / Month | Views Required / Day | Reality Check |
| :--- | :--- | :--- | :--- | :--- |
| Entertainment (e.g. Vyro / MrBeast) | $1.00 – $2.00 | 2.7M – 5.4M | 90k – 180k | Hyper-saturated; use Week 1–2 for fast validation & learning hooks. |
| Mid-Tier Podcasts / Tech / SaaS (Whop) | $2.50 – $4.00 | 1.35M – 2.16M | 45k – 72k | **Optimal Phase 2 target** — far better effort-to-payout ratio. |
| Finance / High-Ticket B2B (Whop) | $4.00 – $6.00 | 0.9M – 1.35M | 30k – 45k | Strict brief rules & originality required; highest upside. |

**Scaling Playbook to €5,000/mo:**
1. **Weeks 1–2 (Validation Sprint):** Validate workflow & Mád's daily consistency. Goal: 30+ clips posted across TikTok, IG Reels, Shorts; hit first 10k+ view clip and first verified payout (> $0).
2. **Weeks 3–4 (CPM Upgrade & Hook Iteration):** Double down on hook templates with > 3s retention; shift 70% of volume from $1 CPM entertainment to **$3–$5 CPM Whop Content Rewards campaigns**.
3. **Month 2–3 (Volume & Owned Distribution):** Run 2–3 themed accounts per platform (avoiding duplicate spam). Reuse winning clips/structures to build **owned theme pages** (sponsorships/affiliate links stack on top of CPM payouts so you aren't capped by campaign pools).

## 3. Hard Sprint Gates (Anti-Time-Waste Protocol)
- **Day 7 Gate:** Mád has verified Vyro + Whop accounts, picked 3 active campaigns (remaining pool > 40%), and posted ≥ 10 clips. *If not → pause engineering immediately.*
- **Day 14 Gate:** ≥ 25 clips posted total, logged in `data/metrics.csv`, top 3 hooks identified.
- **Day 30 Gate:** Decision point — continue & scale into higher-CPM campaigns + Phase 2 automation (Whisper / face-tracking) OR kill/pivot if zero traction or inconsistent partner execution.

## 4. Roles & Division of Labor
- **Shikhar (Engineering / Automation — 6 hrs/wk):**
  - Maintain `clipping-engine` CLI (`yt-dlp` ingest, caption/Whisper transcription, scene detection, deterministic hook ranking, 9:16 vertical crop + burned-in bold subtitles + loudness normalization).
  - Run weekly analytics audit on `data/metrics.csv` to refine hook scoring weights.
  - Zero manual video editing grind; zero cash outlay.
- **Mád (Operations / Distribution — 6 hrs/wk):**
  - Create & verify Vyro.com + Whop Content Rewards + TikTok/IG/YouTube Shorts accounts.
  - Fill `data/campaigns.csv` daily with approved footage links, CPM rates, caps, and remaining pool status.
  - Pick top 3 AI-ranked clips per source video, polish the first 2–3 seconds in CapCut/DaVinci Free (add visual pattern interrupt, verify captions), upload natively to TikTok/Reels/Shorts, submit post URLs into Vyro/Whop tracking.
  - Update `data/metrics.csv` every Sunday.

## 5. Environment Telemetry (Verified 2026-12-18)
- **OS:** macOS
- **Project Path:** `/Users/shikharthakur/Desktop/Everything/Projects/clipping-engine`
- **Python:** `/opt/homebrew/bin/python3.11` (plus system `/usr/bin/python3` 3.9.6 & `/opt/homebrew/bin/python3.14`)
- **Hardware:** Mac **Apple M1 · 8 GB Unified Memory** (`arm64`) — `h264_videotoolbox`, `hevc_videotoolbox`, `prores_videotoolbox` confirmed available!
- **Installed Core Tools:** `ffmpeg 9.0.2` (no `libass` — exports `.ass`/`.srt` sidecars cleanly for CapCut/DaVinci), `ffprobe`, `yt-dlp 2026.08.19`, `poetry`
- **Optional Upgrades (M1-Optimized — Replace `faster-whisper`!):** `mlx-whisper` (Apple Metal GPU, **10–15× real-time**; `faster-whisper` falls back to CPU on Mac!), `whisper.cpp` (Metal fallback), `brew install ffmpeg-full` (native `libass` caption burn-in), `mediapipe` + `silero-vad` (active speaker + silence cuts), `ruff` (linter). Do **not** run 7B–8B Ollama models alongside rendering on 8 GB RAM — cap at `qwen2.5:3b` Q4 (~2 GB).

## 6. Active Campaigns
| Platform | Creator / Brand | CPM | Min Views | Clip Cap | Pool Remaining | Source URL / File | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| _TBD (Mád)_ | — | — | — | — | — | — | Pending Day 7 |

## 7. Weekly Metrics Ledger
| Week | Clips Posted | Total Views | Eligible Views | Gross Payout ($) | Est. EUR (€) | Split Each (€) | Top Hook Pattern |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| W1 (Target) | 15 | 25,000 | 10,000 | $15–$30 | €14–€28 | €7–€14 | _Testing_ |

## 8. Session Log
- **2026-12-18 (Session 1 — Buildout):**
  - Completed full teardown of both pitches (Option 1: 11-bot AI trading repo `day-trader-skill`; Option 2: Vyro/Whop AI clipping).
  - Delivered bilingual PDFs to `~/Documents/` (`partner_proposal_en.pdf`, `partner_proposal_de.pdf`).
  - Selected **Option 2 (Clipping)** for 2–4 week zero-budget sprint.
  - Scaffolded `clipping-engine` with zero-API-cost pipeline (`ingest`, `transcribe` w/ VTT + Whisper adapter, `scenes` w/ ffmpeg + PySceneDetect adapter, `hooks` deterministic scorer, `render` 9:16 + ASS burned captions + loudnorm, `cli`, `tests`, CSV trackers, `MEMORY.md`).
  - **Next Action:** Send Instagram action plan to Mád → wait for first approved campaign source URL/file in `data/campaigns.csv` → run first live batch with `clipengine run`.
- **2026-12-19 (Session 2 — Deep Research & M1 Optimization Audit):**
  - Created [`CLIPPING_DEEP_RESEARCH.md`](CLIPPING_DEEP_RESEARCH.md) synthesizing 20 verified Reddit threads + 6 creator/benchmark sources (plus transparent Instagram indexing note).
  - Verified hardware (**Apple M1, 8 GB RAM**, `h264_videotoolbox` available) — flagged **critical correction**: swap `faster-whisper` recommendation to **`mlx-whisper`** / `whisper.cpp` (Metal) and switch `render.py` to **`h264_videotoolbox -q:v 65` + BT.709 color tags** (~6–7× lower CPU load).
  - Created separate tradebot research dossier at [`../tradebot-rd/TRADEBOT_DEEP_RESEARCH.md`](../tradebot-rd/TRADEBOT_DEEP_RESEARCH.md).
  - Appended cross-platform scan (MDN WebCodecs/WebVTT/WebSockets/SubtleCrypto, old/new Medium 2020–2026 articles, Hacker News critiques, Facebook Reels/Snapchat Spotlight monetization rules, X/Twitter ecosystem, and TRM Labs Claude bot scam warning) to both dossiers.
  - **Next Action:** Wait for Mád to pass **Day 7 Gate** (≥ 10 clips posted + verified accounts) before investing P0/P1 optimization code hours (`videotoolbox`, `silencedetect`, `mlx-whisper`, `libass`/Pillow overlays, `MediaPipe` EMA crop).
- **2026-12-21 (Session 3 — Full v0.2 Autonomous Buildout + Web Studio + Watch Folder):**
  - Shipped **`clipping-engine v0.2`** with zero new pip installs on `/usr/bin/python3`:
    - `jumps.py` (`ffmpeg silencedetect` dead-air jump-cuts + transcript timestamp remapper)
    - `overlays.py` (pure-Pillow RGBA Frame-1 Hook Banner + bold yellow-highlight karaoke captions — works without `libass`!)
    - `render.py` (`h264_videotoolbox -q:v 65` M1 HW encoder + BT.709 color tags + software fallback + zoom punch-ins + `highpass/acompressor/loudnorm`)
    - `transcribe.py` (Apple Silicon `mlx-whisper` Metal priority ahead of `faster-whisper`)
    - `compliance.py` (pre-post Vyro/Whop QA auditor: 1080×1920, duration window, audio, size)
    - `studio.py` + `Launch Clipping Studio.command` (local zero-dep Web Studio at `http://127.0.0.1:8787`)
    - `watcher.py` (`clipengine watch` for `inbox/` drop-to-render + macOS notifications)
  - Verified **6/6 pytest passing**, `doctor` reports `h264_videotoolbox OK` + `Pillow burn-in OK`, Studio HTTP API OK, visual frame QA caught & fixed hook-banner bottom padding (`bbox[1]` offset).
  - **Next Action:** Double-click `Launch Clipping Studio.command`, paste first approved campaign URL (or drop MP4 in `inbox/`), pick top hooks, render & upload natively.
