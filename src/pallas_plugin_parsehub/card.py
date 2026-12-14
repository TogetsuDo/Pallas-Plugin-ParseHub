from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont, ImageOps

WIDTH = 1080
HEIGHT = 720
COVER_HEIGHT = 420
MAX_COVER_BYTES = 4 * 1024 * 1024
MAX_COVER_PIXELS = 20_000_000
_FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
)


def _font(size: int, *, bold: bool = False):
    paths = _FONT_PATHS
    if bold:
        paths = (
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            *paths,
        )
    for path in paths:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _lines(text: str, font, draw: ImageDraw.ImageDraw, width: int, limit: int):
    text = " ".join(text.replace("\u200b", "").split())
    lines: list[str] = []
    current = ""
    truncated = False
    for char in text:
        if current and draw.textlength(current + char, font=font) > width:
            lines.append(current.rstrip())
            current = char.lstrip()
            if len(lines) == limit:
                truncated = True
                break
        else:
            current += char

    if current and len(lines) < limit:
        lines.append(current.rstrip())
    if truncated and lines:
        last = lines[-1].rstrip()
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines[:limit]


def render_card(parsed, cover: Path | None, output: Path) -> None:
    image = Image.new("RGB", (WIDTH, HEIGHT), "#11191f")
    if cover and cover.is_file() and cover.stat().st_size <= MAX_COVER_BYTES:
        try:
            with Image.open(cover) as source:
                if source.width * source.height > MAX_COVER_PIXELS:
                    raise ValueError("cover image is too large to render")
                source.load()
                source = ImageOps.exif_transpose(source)
                cropped = ImageOps.fit(
                    source.convert("RGB"),
                    (WIDTH, COVER_HEIGHT),
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.38),
                )
                image.paste(cropped, (0, 0))
        except (OSError, ValueError):
            pass

    draw = ImageDraw.Draw(image)
    platform = str(
        getattr(getattr(parsed, "platform", None), "display_name", "") or "ParseHub"
    ).strip()
    title = str(getattr(parsed, "title", "") or "").strip()
    content = str(getattr(parsed, "content", "") or "").strip()
    if not title:
        title, content = content or "ParseHub link", ""

    draw.rectangle((0, COVER_HEIGHT, WIDTH, HEIGHT), fill="#11191f")
    draw.rectangle((60, 457, 126, 462), fill="#9ed9bd")
    draw.text(
        (60, 433),
        f"TODAY  /  {platform.upper()}",
        font=_font(22),
        fill="#9ed9bd",
    )
    title_font = _font(43, bold=True)
    title_lines = _lines(title, title_font, draw, WIDTH - 120, 2)
    for index, line in enumerate(title_lines):
        draw.text(
            (60, 482 + index * 52),
            line,
            font=title_font,
            fill="#f5f7f8",
        )

    body_y = 590 if len(title_lines) > 1 else 548
    if content and content != title:
        body_font = _font(21)
        for index, line in enumerate(_lines(content, body_font, draw, WIDTH - 120, 2)):
            draw.text(
                (60, body_y + index * 29),
                line,
                font=body_font,
                fill="#b7c1c7",
            )

    raw_url = str(getattr(parsed, "raw_url", "") or "")
    try:
        source = urlsplit(raw_url).hostname or platform
    except ValueError:
        source = platform
    draw.text(
        (60, 674),
        f"{source}  ·  {date.today():%Y.%m.%d}",
        font=_font(18),
        fill="#7f8d95",
    )
    draw.text((WIDTH - 220, 674), "PARSEHUB", font=_font(18, bold=True), fill="#9ed9bd")
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, "JPEG", quality=90, optimize=True)
