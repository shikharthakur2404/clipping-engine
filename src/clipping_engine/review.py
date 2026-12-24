"""A review page for clients: one zip with the clips and a page to approve or comment on them."""

from __future__ import annotations

import html
import zipfile
from pathlib import Path
from typing import Any

from clipping_engine.brand import Brand

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
:root {{ color-scheme: light dark; --line: #8886; --mark: {mark}; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0 auto; max-width: 1100px; padding: 20px 16px 60px; font: 1rem/1.5 system-ui, sans-serif; }}
h1 {{ margin: 0 0 4px; font-size: 1.6rem; }}
.logo {{ display: block; max-width: 240px; max-height: 90px; margin-bottom: 14px; }}
.clips {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr)); gap: 28px 22px; margin: 24px 0; }}
video {{ max-width: 100%; max-height: 70vh; aspect-ratio: 9 / 16; border-radius: 10px; background: #000; }}
h2 {{ margin: 8px 0; font-size: 1.05rem; overflow-wrap: anywhere; }}
label {{ display: flex; align-items: center; gap: 8px; min-height: 40px; }}
input {{ width: 20px; height: 20px; accent-color: var(--mark); }}
textarea {{ width: 100%; padding: 10px; border: 1px solid var(--line); border-radius: 6px; font: inherit; }}
button {{ min-height: 44px; padding: 0 18px; border: 1px solid var(--line); border-radius: 6px; font: inherit; font-weight: 700; cursor: pointer; }}
:focus-visible {{ outline: 3px solid var(--mark); outline-offset: 2px; }}
</style>
</head>
<body>
{logo}<h1>{title}</h1>
{source}<p>Watch each clip, then approve it or say what to change. At the end, copy your answer and send it back.</p>
<div class="clips">{clips}</div>
<h2>Your answer</h2>
<textarea id="answer" rows="8" readonly aria-label="Your answer"></textarea>
<p><button id="copy" type="button">Copy my answer</button></p>
<script>
const clips = [...document.querySelectorAll("article")];
const answer = document.getElementById("answer");
function write() {{
  answer.value = clips.map((clip, i) => {{
    const choice = clip.querySelector("input:checked");
    const note = clip.querySelector("textarea").value.trim();
    return `Clip ${{i + 1}}, ${{clip.dataset.title}}: ${{choice ? choice.value : "not decided"}}${{note ? ". " + note : ""}}`;
  }}).join("\\n");
}}
document.addEventListener("input", (event) => {{ if (event.target !== answer) write(); }});
document.getElementById("copy").addEventListener("click", async () => {{
  answer.select();
  // Opened from a folder, browsers may refuse the modern way.
  try {{ await navigator.clipboard.writeText(answer.value); }} catch (err) {{ document.execCommand("copy"); }}
  document.getElementById("copy").textContent = "Copied";
}});
write();
</script>
</body>
</html>
"""


def build_review(clips: list[dict[str, Any]], brand: Brand, folder: Path, source: str = "") -> Path:
    """Write review.zip next to the clips. It opens without internet and needs no account."""
    cards = []
    for number, clip in enumerate(clips, start=1):
        title = html.escape(clip["suggested_title"], quote=True)
        cards.append(
            f'<article data-title="{title}"><video controls playsinline preload="metadata" '
            f'src="{html.escape(Path(clip["video_path"]).name)}#t=0.1"></video><h2>{number}. {title}</h2>'
            f'<label><input type="radio" name="c{number}" value="approved" /> Approve</label>'
            f'<label><input type="radio" name="c{number}" value="please change" /> Please change</label>'
            f'<textarea rows="2" aria-label="Comment on clip {number}" placeholder="What should change?">'
            "</textarea></article>"
        )
    has_logo = bool(brand.logo) and Path(brand.logo).is_file()
    page = _PAGE.format(
        title=html.escape(f"Clips for {brand.name}" if brand.name else "Your clips"),
        source=f"<p>From: {html.escape(source)}</p>\n" if source else "",
        mark=brand.highlight,
        logo='<img class="logo" src="logo.png" alt="" />\n' if has_logo else "",
        clips="".join(cards),
    )
    target = folder / "review.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as bundle:  # video does not compress
        bundle.writestr("clips/index.html", page)
        if has_logo:
            bundle.write(brand.logo, "clips/logo.png")
        for clip in clips:
            path = Path(clip["video_path"])
            bundle.write(path, f"clips/{path.name}")
    return target
