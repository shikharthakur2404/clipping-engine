"""Client presets: colors, font and logo that every clip for that client uses."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from clipping_engine.ingest import slugify

CORNERS = {"top-left": "Top left", "top-right": "Top right", "above-captions": "Above the captions"}
LOGO_BOX = (330, 104)

_MAC = "/System/Library/Fonts/Supplemental/"
_WIN = "C:/Windows/Fonts/"
_FONTS = {
    "Arial Black": (_MAC + "Arial Black.ttf", _WIN + "ariblk.ttf"),
    "Impact": (_MAC + "Impact.ttf", _WIN + "impact.ttf"),
    "Verdana Bold": (_MAC + "Verdana Bold.ttf", _WIN + "verdanab.ttf"),
    "Trebuchet Bold": (_MAC + "Trebuchet MS Bold.ttf", _WIN + "trebucbd.ttf"),
    "Georgia Bold": (_MAC + "Georgia Bold.ttf", _WIN + "georgiab.ttf"),
}


@dataclass(frozen=True)
class Brand:
    """How one client's clips look. The defaults are the Studio's own style."""

    name: str = ""
    highlight: str = "#facc15"  # the spoken word, and the banner's first line
    box: str = "#0c1222"  # banner background
    edge: str = "#38bdf8"  # banner border
    font: str = ""  # a name from fonts(), or the client's own font file
    logo: str = ""
    corner: str = "top-left"
    never: str = ""  # words this client never wants clipped, separated by commas
    channel: str = ""  # their YouTube channel, the way the user entered it
    channel_id: str = ""
    per_video: int = 5  # clips to make from each new video

    @property
    def slug(self) -> str:
        return slugify(self.name)

    def unwanted(self, said: str) -> str:
        """Return the first unwanted word that is said, or "". "lawsuit" also finds "lawsuits"."""
        words = (word.strip() for word in re.split(r"[,;\n]", self.never))
        return next((w for w in words if w and re.search(rf"(?<!\w){re.escape(w)}", said, re.I)), "")


PLAIN = Brand()


def fonts() -> dict[str, str]:
    """Return the bold fonts installed on this computer, by name."""
    found = {}
    for name, paths in _FONTS.items():
        path = next((p for p in paths if Path(p).is_file()), None)
        if path is not None:
            found[name] = path
    return found


def font_path(brand: Brand) -> str:
    """Return the font file to use, or "" for the default."""
    return fonts().get(brand.font, brand.font if Path(brand.font).is_file() else "")


def logo_spot(brand: Brand) -> tuple[int, int]:
    """Return where the logo's top left corner goes on a 1080x1920 frame."""
    from PIL import Image  # type: ignore[import-not-found]

    with Image.open(brand.logo) as logo:
        width = logo.width
    if brand.corner == "above-captions":
        return (1080 - width) // 2, 1230  # clear of three caption lines
    # Under the tallest hook banner, because TikTok and Reels cover the top edge with buttons.
    return (48 if brand.corner == "top-left" else 1080 - width - 48), 420


def load_brands(root: Path) -> dict[str, Brand]:
    """Return every saved client by its short name."""
    brands = {}
    for path in sorted((root / "clients").glob("*/brand.json")):
        try:
            brand = Brand(**json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError):
            print(f"{path} is damaged, so that client is left out.")
            continue
        # Only file names are saved, so the project folder can move to another computer.
        files = {field: path.parent / getattr(brand, field) for field in ("logo", "font")}
        found = {field: str(file) for field, file in files.items() if file.is_file()}
        brands[path.parent.name] = replace(brand, **found)
    return brands


def _decode(data_url: str) -> bytes:
    """Read a file the browser sent as a data: address."""
    return base64.b64decode(data_url.partition("base64,")[2], validate=True)


def _keep(folder: Path, kind: str, suffix: str, data: bytes) -> str:
    # Named by content, so a replaced file is never mistaken for the one already in memory.
    path = folder / f"{kind}-{hashlib.sha256(data).hexdigest()[:10]}{suffix}"
    path.write_bytes(data)
    return path.name


def save_brand(root: Path, form: dict[str, Any]) -> Brand:
    """Create or update a client from the Studio's form. Raises ValueError for bad input.

    ``logo_file`` and ``font_file`` may hold new files as data: addresses.
    """
    from PIL import Image, ImageFont  # type: ignore[import-not-found]

    name = " ".join(str(form.get("name", "")).split())[:60]
    if not re.search(r"\w", name):
        raise ValueError("give the client a name")
    brand = replace(load_brands(root).get(slugify(name), PLAIN), name=name)
    for field in ("highlight", "box", "edge"):
        color = str(form.get(field, getattr(brand, field)))
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"{field} is not a color like #facc15")
        brand = replace(brand, **{field: color})
    corner = form.get("corner", brand.corner)
    if corner not in CORNERS:
        raise ValueError("unknown logo position")
    font = str(form.get("font", brand.font))
    if font not in ("", brand.font, *fonts()):
        raise ValueError("unknown font")
    channel_id = str(form.get("channel_id", brand.channel_id))
    if not re.fullmatch(r"(UC[\w-]{22})?", channel_id):
        raise ValueError("that is not a YouTube channel")
    brand = replace(
        brand,
        corner=corner,
        font=font,
        never=str(form.get("never", brand.never))[:1000],
        channel=str(form.get("channel", brand.channel))[:200],
        channel_id=channel_id,
        per_video=max(1, min(10, int(form.get("per_video", brand.per_video)))),
    )

    folder = root / "clients" / brand.slug
    folder.mkdir(parents=True, exist_ok=True)
    if form.get("logo_file"):
        try:
            # Only plain picture formats: some others make Pillow start other programs.
            data = io.BytesIO(_decode(form["logo_file"]))
            picture = Image.open(data, formats=("PNG", "JPEG", "WEBP")).convert("RGBA")
        except Exception as exc:  # Pillow raises many kinds for a broken picture
            raise ValueError("the logo is not a picture the Studio can read, use a PNG or JPG") from exc
        picture.thumbnail(LOGO_BOX)
        out = io.BytesIO()
        picture.save(out, format="PNG")
        brand = replace(brand, logo=_keep(folder, "logo", ".png", out.getvalue()))
    if form.get("font_file"):
        try:
            data = _decode(form["font_file"])
            ImageFont.truetype(io.BytesIO(data), 40)
        except Exception as exc:
            raise ValueError("the font is not a .ttf or .otf file the Studio can read") from exc
        brand = replace(brand, font=_keep(folder, "font", ".ttf", data))
    names = {"logo": Path(brand.logo).name, "font": Path(brand.font).name}
    text = json.dumps({**asdict(brand), **names}, indent=1, ensure_ascii=False)
    (folder / "brand.json").write_text(text, encoding="utf-8")
    return load_brands(root)[brand.slug]
