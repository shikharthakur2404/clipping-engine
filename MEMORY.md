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
  - Hook weights (`data/hook_weights.json`) update by themselves when results are saved in the Studio. Run `clipengine learn` only after editing `data/metrics.csv` by hand.
  - Zero manual video editing grind; zero cash outlay.
- **Mád (Operations / Distribution — 6 hrs/wk):**
  - Create & verify Vyro.com + Whop Content Rewards + TikTok/IG/YouTube Shorts accounts.
  - Fill `data/campaigns.csv` daily with approved footage links, CPM rates, caps, and remaining pool status.
  - Pick top 3 AI-ranked clips per source video, polish the first 2–3 seconds in CapCut/DaVinci Free (add visual pattern interrupt, verify captions), upload natively to TikTok/Reels/Shorts, submit post URLs into Vyro/Whop tracking.
  - Press **I posted it** in the Studio right after posting, and every Sunday enter views and payout on the **Results** page. That writes `data/metrics.csv`.

## 5. Environment Telemetry (Verified 2026-12-18)
- **OS:** macOS
- **Project Path:** `/Users/shikharthakur/Desktop/Everything/Projects/clipping-engine`
- **Python:** `/opt/homebrew/bin/python3.11` (plus system `/usr/bin/python3` 3.9.6 & `/opt/homebrew/bin/python3.14`)
- **Hardware:** Mac **Apple M1 · 8 GB Unified Memory** (`arm64`) — `h264_videotoolbox`, `hevc_videotoolbox`, `prores_videotoolbox` confirmed available!
- **Installed Core Tools:** `ffmpeg 9.0.2` (no `libass` — exports `.ass`/`.srt` sidecars cleanly for CapCut/DaVinci), `ffprobe`, `yt-dlp 2026.08.19`, `poetry`
- **Optional Upgrades (M1-Optimized — Replace `faster-whisper`!):** `mlx-whisper` (Apple Metal GPU, **10–15× real-time**; `faster-whisper` falls back to CPU on Mac!), `whisper.cpp` (Metal fallback), `brew install ffmpeg-full` (native `libass` caption burn-in), `mediapipe` + `silero-vad` (active speaker + silence cuts), `ruff` (linter). Do **not** run 7B–8B Ollama models alongside rendering on 8 GB RAM — cap at `qwen2.5:3b` Q4 (~2 GB).
- **Auto Speaker on the Mac:** install into the launcher's Python: `/usr/bin/python3 -m pip install mediapipe`. mediapipe 1.x no longer ships its face model, so the first use downloads it once (3.8 MB) to `~/.cache/clipping-engine/`.
- **Second verified platform (2026-12-24):** Windows 11, AMD CPU, `ffmpeg 9.1`, Python 3.9.25 + 3.11.9, `libx264` software encoding.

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
- **2026-12-24 (Session 4 — v0.3 Speaker Framing, Campaign Briefs, Learning Loop & Guided Studio):**
  - Shipped **`clipping-engine v0.3.0`**:
    - `tracking.py` (new): `--layout auto_speaker`. Samples 5 fps, OpenCV proposes face regions, mediapipe confirms them and measures lip opening, weighted by loudness. Viterbi picks the speaker, EMA α = 0.15 smooths the pan, scene cuts reset it, and it becomes one FFmpeg crop expression. Falls back to OpenCV only, then to center crop.
    - `hooks.py`: `astats` loudness spikes (`audio_spike`), learned weights, strict clip-length limits, optional Ollama re-rank of the top 12 (`keep_alive: 0` frees its RAM before rendering), and one `select_clips()` for `run`, `studio` and `watch`.
    - `overlays.py` / `render.py`: captions drawn as a strip and cached, `--opening-punch`, `--progress-bar`, `--vignette`, and a quarter-size background blur.
    - `compliance.py`, `sheets.py` (new), `data/campaigns.csv`: `--campaign` applies min/max length, hashtags and credit to ranking, audit and `publish_kit.json`, and warns when the pool is under 40%. New optional columns: `min_sec`, `max_sec`, `required_hashtags`, `credit_note`.
    - `feedback.py` (new) + `clipengine learn`: weights stay within 0.5–1.5 and need at least 3 clips per tag.
    - `studio.py`: guided 4-step flow with icons, campaign menu, ±3 s trim sliders, first-frame and banner preview, phone access behind a key, save buttons.
    - `Launch Clipping Studio.bat` (new) for Windows.
  - Defects confirmed in v0.2 and fixed: `--punch-zoom` never alternated (constant 6% zoom); BT.709 primaries/transfer tags were missing in the output with FFmpeg 9.1; pixels were flagged 10240:10239 instead of square; emoji in a video title crashed Windows; semicolon CSVs from German Excel loaded as empty campaigns and zero-view clips; a quote in a subtitle broke the Studio banner field and could run script; the Studio sent video without the byte ranges Safari asks for.
  - **Verified on Windows (software encoding):** 73/73 tests on Python 3.9.25 without numpy/OpenCV/mediapipe and on 3.11.9 with them; `doctor` exit 0; command-line and Studio renders with frame inspection. On public-domain NASA podcast footage (3 people, 9 camera cuts), lip movement picked the person talking in 100% of 2 s windows in 7 of 8 stretches and 71% in the other; center crop showed a listener in the same shots. Same 12 s blur clip: 11.0 s → 4.1 s. Captions for 120 words: 1.82 s → 0.35 s, pixel-identical. Face tracking costs 22–43 ms per sampled frame.
  - **Verified on macOS (`h264_videotoolbox`, FFmpeg 9.0.2):** Merged `clipping-engine#1` (`v0.3.0`). Confirmed `h264_videotoolbox` and `libx264` produce identical yuv/bt709 luma (`58` unvignetted center, `44` vignette corner); updated `test_progress_bar_grows_and_vignette_darkens_only_the_corners` in `tests/test_render_polish.py` to assert against an unvignetted baseline render rather than a hardcoded FFmpeg 9.1 pixel value. `pytest` (`73 passed`) and `clipping_engine.cli doctor` (`exit 0`, `h264_videotoolbox (M1 HW) OK`) pass on `/usr/bin/python3`.
  - **Not verified yet:** M1 render timing and `--layout auto_speaker` on real footage with optional CV/Whisper deps installed; Safari and a physical iPhone or Android over Wi-Fi; Ollama with the real model (tested against a stand-in server); the loudness-spike threshold on real campaign audio; a speaker change inside one continuous real shot (tested with synthetic faces).
  - **Next Action:** Run one `--layout auto_speaker` render on real footage, open the Studio from a phone, and log ≥ 10 posted clips to unlock `learn` weights (Day 7 gate).
- **2026-12-24 (Session 5 — v0.4 Live Campaign Board, Alerts, Settings & Market Check):**
  - Shipped **`clipping-engine v0.4.0`** on branch `feat/campaign-board` (builds on the v0.3 pull request):
    - `board.py` (new): open campaigns from Content Rewards' two public Discover pages (allowed by robots.txt, not forbidden by its terms), every 30 minutes, with the last list kept offline. New campaigns are missing from the clipping page, so both pages are needed. `clipengine campaigns` prints the list.
    - `notify.py` (new): four alert categories with switches, a minimum pay filter, reminders that survive a restart, and optional phone push through ntfy.
    - `studio.py`: Campaign step, Alerts list, Settings page (`#settings`), calm light/dark/night colors, remembered choices in `work/settings.json`, and an "I posted it" button that warns before the 30-minute submission limit.
    - `.github/workflows/campaign-alerts.yml` (new): free cloud watcher. Off until the `NTFY_TOPIC` secret exists and the file is on the default branch.
  - **Decision: never read Vyro automatically.** Its clipper rules ban automation and threaten a permanent ban, which would cost the account that earns.
  - Market check in `CLIPPING_DEEP_RESEARCH.md` section 7. Key point: a typical approved campaign clip earns about $7 after fees, while a client pays roughly $25 to $50 per clip.
- **2026-12-24 (Session 6 — v0.5 Helper, Clients, Results & Security):**
  - Shipped **`clipping-engine v0.5.0`** on branch `feat/campaign-board`:
    - `helper.py` (new): lists what to do next, answers typed questions from our own data (typos are repaired) and makes clips on request. Fixed rules, no AI needed. Ollama may only pick the topic of a question no rule matches.
    - Automatic clips: a switch in Settings makes clips from every new inbox video and sends an alert. One video at a time, because two would not fit in 8 GB.
    - `brand.py`, `review.py` (new): client looks (logo, colors, font, `--client`) and a review zip for clients. Logos sit at y=420 or y=1230, because apps cover the top edge.
    - `ledger.py` (new): the check before posting, "I posted it" with undo, and the Results page that writes `data/metrics.csv` and updates hook weights.
  - **Decision: `data/campaigns.csv` and `data/metrics.csv` are no longer in Git.** The repository is public and they now hold real earnings. Templates are `data/*.example.csv`. **After pulling this version, check that your own two files are still there. If Git refuses the pull because you changed them, copy them somewhere safe first.**
  - Security: an independent review found three holes, all confirmed by attack tests and closed: the helper could open videos outside the inbox, the phone key was guessable because one request could carry 300,000 guesses, and on Windows a website could make the Studio contact another computer. Also new: strict page rules (CSP by script hash), a switch that ends phone access, clips without source metadata, no playlists disguised as videos, and the cloud job pinned to exact commits.
  - **Rule for new Studio routes:** a path from a request goes through `may_open()` or `is_allowed_video()` before anything touches the disk.
  - Cloud alerts are on for the fork `sidd-24/clipping-engine`: a real run on GitHub succeeded and its test alert reached ntfy.sh.
  - Campaigns that look like gambling (casino, slots, "rips") get a warning, no alert, and are never suggested.
  - Fixed: opening Settings directly showed no alert choices, and changing one then reset the others.
  - What platforms allow to be automated: `CLIPPING_DEEP_RESEARCH.md` section 7. New since November 2: free, public YouTube uploads through one's own API project.
- **2026-12-24 (Session 7 — v0.6 Client Channels):**
  - Shipped **`clipping-engine v0.6.0`** on branch `feat/campaign-board`:
    - `channels.py` (new): watches clients' YouTube channels through the public feed. New videos become clips in the client's look, a review page and an alert, without anyone pressing a button.
    - The same happens with files in `inbox/<client>/`. **Prefer this way:** YouTube's terms do not allow downloads without its own permission, even when the client agrees.
    - Clips that mention a client's unwanted words are left out. The Post step has a menu with the last 20 videos.
  - **Fixed: subtitles from links were always English.** A German video got YouTube's English translation burned in. Links now use the language that is spoken.
  - Fixed: videos without subtitles got a banner that said "Clip 1", and a new file with an old name reused the old transcript.
  - Tested with a stand-in for YouTube and with real channel feeds. **A real download from YouTube was not tested.**
