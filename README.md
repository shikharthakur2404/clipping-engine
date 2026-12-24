# clipping-engine

Zero-budget local pipeline for turning approved long-form campaign videos (Vyro / Whop) into 9:16 vertical short-form clips with hook ranking, active-speaker framing, loudness normalization, and bold burned-in captions.

## Start the Studio

| Device | How |
| :--- | :--- |
| **Mac** | Double-click `Launch Clipping Studio.command` |
| **Windows** | Double-click `Launch Clipping Studio.bat`. It checks your tools first and names anything missing. |
| **iPhone / Android** | Start the Studio on your computer, press **Use on your phone**, and open that link on the phone (same Wi-Fi). The computer renders; the phone picks, trims, previews and saves. |

The Studio walks through five steps: Campaign, Video, Hooks, Render, Post. The step to do now is lit up, with a line that says what to press next. **Settings** holds colors (with a warm, dim Night look), alerts, automatic clips, clients, clip style and a system check.

## The Helper
At the top of the Studio, the helper lists what to do next, each with a button. You can also type to it, and typos are fine:

| Say | It does |
| :--- | :--- |
| `make 3 clips from talk.mp4`, or paste a video link | Finds the best moments and renders them in your saved style. Your phone can lock, and an alert tells you when they are ready. |
| `best campaign for TikTok over $1.50` | Shows the three with the most money left per clipper. It never suggests gambling. |
| `how much did I earn` | Adds up your real results |
| `where do I post`, `how do I get paid`, `do I need #ad`, `can I clip MrBeast` | Explains it in a few sentences |

It runs on your computer without any AI. If [Ollama](https://ollama.com) with `qwen2.5:3b` is running, that model may pick the topic of a question the helper does not recognize. It never writes the answer or starts work.

**Automatic clips:** switch on *Make clips from every new video in the inbox folder* in Settings. Nothing is ever posted for you.

## Paid Campaigns and Alerts

The **Campaign** step lists open paid campaigns from Content Rewards and updates itself every half hour. Offline, it keeps the last list and refreshes within about a minute of being back online. **Use it** adds a campaign to `data/campaigns.csv`, and its live budget is followed from then on. In a terminal: `clipengine campaigns`.

Campaigns whose name points to gambling carry a warning and never raise an alert, because advertising gambling can be illegal, for example in Germany.

Vyro is not read automatically, because its clipper rules ban automation and threaten a permanent ban. Use Vyro's own email or Discord alerts instead.

| Alert | When |
| :--- | :--- |
| New campaigns | A campaign appears that pays at least what you set, or one of yours opens again |
| Budgets and status | One of yours drops below 40% of its budget, or stops |
| Finished clips | A render is done or failed, also for the videos of your clients |
| Deadlines | 10 minutes before Content Rewards' 30-minute limit, after you press **I posted it** |
| Results to add | 3 days after a post, to enter its views and payout |

**On your phone:** turn on *Also send alerts to my phone* in Settings and follow the note there. It uses the free [ntfy](https://ntfy.sh) app. Alerts then travel through ntfy.sh, a public service, so keep the name it shows to yourself.

**With your computer off (free):** `.github/workflows/campaign-alerts.yml` checks for new campaigns twice an hour on GitHub's servers.
1. It has to be on your repository's default branch.
2. Add a repository secret `NTFY_TOPIC` with the name from Settings.
3. Enable workflows on the Actions tab and run **Campaign alerts** once, with the test box ticked to see an alert arrive. The first run only learns which campaigns are already there.

Then switch off *New campaigns* in the Studio, or you get each one twice. GitHub pauses schedules in repositories without activity for 60 days.

## Clients
Save a client once under **Settings, Clients**: logo, colors, font, words they never want clipped, and how many clips they get per video. Pick the client in the Render step, or use `--client "Name"` in a terminal. The logo sits below the hook banner or above the captions, because TikTok and Instagram cover the top edge with their own buttons.

**The review page** packs the clips into one zip. The client unzips it on a computer, opens `index.html`, approves or comments, and copies the answer back to you. It needs no account and no internet.

### New videos become clips by themselves
While the Studio is open, a client's new videos turn into clips in their look, plus a review page. An alert tells you, and the helper lists what is waiting for you. There are two ways in:

| | How | Good to know |
| :--- | :--- | :--- |
| **Their file** | Put it in `inbox/<client>/`, with a `.vtt` or `.srt` file of the same name if they have one | Best quality, and it breaks no rule |
| **Their YouTube channel** | Paste the channel link in the client's settings | [YouTube's terms](https://www.youtube.com/t/terms) do not allow downloads without YouTube's own permission, even when the client agrees |

- Videos that are already on a channel when you add it are left alone. **Make clips from the newest video now** starts on the latest one.
- The channel is checked every 15 minutes. After a break, the Studio catches up on the last 15 uploads.
- It skips Shorts and waits until streams and premieres are over. It also waits up to a day for YouTube to write the subtitles, unless speech to text is installed.
- A failed download is tried three times before you get an alert. Videos over 4 hours are not started by themselves.
- Clips in which one of the client's unwanted words is said are left out, and the Studio says so. It finds words, not topics, so watch the clips before you send them.
- Only the last three downloads per channel stay on the disk.
- The hook ranking knows English phrases best. In other languages it goes by numbers, questions and loud moments.

## Before You Post, and After
In the Post step, choose where the clip goes. The Studio then checks what usually gets a clip rejected:
- the ad label at the very start of the text. For posts in German, set it to `Anzeige #ad` in Settings, because [German media authorities do not accept `#ad` alone](https://www.blm.de/files/pdf2/251016_blm_obacht_ausgabe05-v251017.pdf)
- the campaign's hashtags and handles, and whether it pays on that app
- whether you already posted the same moment there, or used it for another campaign

It cannot read rules that are only visible after joining, so read the campaign page too.

Press **I posted it** and the clip appears under **Results**. Enter its views and payout there after a few days. That fills `data/metrics.csv` and updates the hook weights by itself.

## Security and Privacy
- The Studio only answers this computer. Phones can connect after you press **Use on your phone**, and only with the key in that link, which is too long to guess. **Turn off phone access** ends it for every phone.
- Phones can use links and `inbox/` files, not other files on your computer.
- The phone connection is not encrypted, so use it only on a Wi-Fi you trust.
- Other websites cannot use or embed the Studio, and the page may only run its own script.
- Finished clips carry no data from the source file, such as the place a phone video was filmed.
- `data/campaigns.csv`, `data/metrics.csv`, `clients/`, `work/` and `output/` are ignored by Git, so earnings, client files and the alert name never reach GitHub.
- The Studio downloads the campaign list and the videos you ask for. Only alerts are sent out, through ntfy.sh and only if you switch that on. They name campaigns, clients, video files and clip titles.

## Core Stack (€0)
- **Required:** `ffmpeg`, `ffprobe`, `yt-dlp`, and Python 3.9+ with Pillow (`pip install pillow`). Mac: `brew install ffmpeg yt-dlp`. Windows: `winget install Gyan.FFmpeg yt-dlp.yt-dlp`.
- **Zero-download defaults:** WebVTT/SRT auto-captions from `yt-dlp` + native `ffmpeg` scene-cut detection + deterministic 0-token hook scoring.
- **Follow the speaker:** `/usr/bin/python3 -m pip install mediapipe` on the Mac, because the launcher uses that Python, or `py -3 -m pip install mediapipe` on Windows. The first use downloads Google's face model once (3.8 MB), then it works offline. With only OpenCV installed it still tracks, less reliably. With neither, it center-crops.
- **Raw MP4s without captions:** `pip install mlx-whisper` (Apple Silicon) or `pip install faster-whisper` (Windows).
- **Subtitles from links** are in the language that is spoken in the video. `--language de` picks another one.
- **Everything at once:**
  ```zsh
  python3.11 -m venv .venv && source .venv/bin/activate
  pip install -e ".[dev,ml]"
  ```

## Quick Commands
```zsh
# Check local toolchain readiness
PYTHONPATH=src python3.11 -m clipping_engine.cli doctor

# Process a local approved campaign MP4 (or YouTube URL) into top 5 vertical 9:16 clips
PYTHONPATH=src python3.11 -m clipping_engine.cli run /path/to/source.mp4 --top-n 5 --layout blur

# Apply a campaign brief and follow whoever is talking
PYTHONPATH=src python3.11 -m clipping_engine.cli run /path/to/source.mp4 --campaign "acme" --layout auto_speaker

# Turn logged results into better hook ranking
PYTHONPATH=src python3.11 -m clipping_engine.cli learn

# Inspect workspace metrics & recent outputs
PYTHONPATH=src python3.11 -m clipping_engine.cli status
```

| Option for `run` | Effect |
| :--- | :--- |
| `--client "Name"` | Uses a saved client's logo, colors and font. |
| `--layout auto_speaker` | Pans to whoever is talking and jumps with camera cuts. Reports when it had to center-crop. |
| `--opening-punch` | Pushes in to 1.08x over the first 1.5 s, then cuts back. |
| `--punch-zoom` | Alternates a 6% zoom every 3 s (`crop` and `auto_speaker`). |
| `--progress-bar`, `--vignette` | Animated bar along the top edge; subtle dark corners. |
| `--ollama` | Re-ranks the top 12 with a local `qwen2.5:3b` (`ollama pull qwen2.5:3b`). Skipped if Ollama is not running. |

Outputs are written to `output/<slug>/`:
- `clip_01.mp4` ... `clip_0N.mp4` (1080x1920 H.264/AAC, normalized `-14 LUFS`, bold synced captions)
- `clip_01.ass` ... `clip_0N.ass` (editable subtitle tracks if polishing in CapCut / DaVinci)
- `publish_kit.json` (timestamps, hook scores, campaign brief, ready-to-paste post text, compliance checks)

## Campaigns and Learning
**`data/campaigns.csv`** drives `--campaign` and the Studio menu. **Use it** creates the file, or copy `data/campaigns.example.csv`. Rows whose `status` is `template`, `closed` or empty are ignored. These optional columns hold the brief:

| Column | Example | Used for |
| :--- | :--- | :--- |
| `min_sec`, `max_sec` | `20`, `45` | Clip selection and the compliance check. Silence cuts never go below the minimum. |
| `required_hashtags` | `#ad #brand` | Post text |
| `credit_note` | `Credit @creator` | Post text |
| `campaign_url` | Content Rewards link | Live budget and status |
| `pool_remaining_pct` | `35` | Warns below 40 |

**`data/metrics.csv`** feeds `learn`. The **Results** page fills it in. To add rows by hand, start from `data/metrics.example.csv` and put the clip's `reasons` tags from `publish_kit.json` into `hook_type`, separated by semicolons. `learn` compares views and payout per tag and saves multipliers between 0.5 and 1.5 to `data/hook_weights.json`, which `run`, `studio` and `watch` then use. A tag needs at least 3 posted clips before its weight moves.

Both files also load when German Excel saves them with semicolons and decimal commas.

## Tests
```zsh
python3 -m pytest -v
```

## Operational Rules
- Only process **approved campaign footage** per Vyro / Whop brief rules.
- Always polish the first 2–3 seconds (tight cut, visual pattern interrupt, caption check) before posting—raw automated dumps get throttled.
- The visual effects are ordinary editing. Nothing here has been shown to change how TikTok or Instagram classify a clip.
- Read and update [`MEMORY.md`](MEMORY.md) after every session.
