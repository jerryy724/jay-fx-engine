"""JAY CRYPTO TREND — clean, premium Telegram card generator.

Public API intentionally preserves the function names and argument signatures
used by the existing project. Cards contain one clear headline only; details
belong in the Telegram caption, not inside the artwork.
"""

from io import BytesIO
import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BRAND = "JAY CRYPTO TREND"
WIDTH = 1200
HEIGHT = 675

# Bright, high-contrast palette: deep blue with electric blue, teal and gold.
BG_TOP = (8, 22, 48)
BG_BOTTOM = (13, 54, 91)
BLUE = (45, 139, 255)
CYAN = (58, 222, 220)
GOLD = (232, 193, 103)
WHITE = (250, 252, 255)
SOFT_WHITE = (220, 233, 247)
BUY = (47, 224, 164)
SELL = (255, 91, 112)


def _font(size, bold=True):
    """Load a clean sans-serif font with portable Linux/Windows fallbacks."""
    candidates = (
        [
            "DejaVuSans-Bold.ttf",
            "LiberationSans-Bold.ttf",
            "Arial Bold.ttf",
            "arialbd.ttf",
        ]
        if bold
        else [
            "DejaVuSans.ttf",
            "LiberationSans-Regular.ttf",
            "Arial.ttf",
            "arial.ttf",
        ]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size=size)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def _gradient_background():
    """Create a luminous, softly blurred gradient while retaining crisp type."""
    image = Image.new("RGB", (WIDTH, HEIGHT))
    pixels = image.load()
    for y in range(HEIGHT):
        t = y / max(1, HEIGHT - 1)
        # Smooth vertical blend.
        t = t * t * (3.0 - 2.0 * t)
        color = tuple(
            int(BG_TOP[i] * (1.0 - t) + BG_BOTTOM[i] * t)
            for i in range(3)
        )
        for x in range(WIDTH):
            pixels[x, y] = color

    # Build the soft colour blooms on a separate layer and blur only that layer.
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((720, -220, 1390, 450), fill=(*BLUE, 105))
    gd.ellipse((-250, 330, 460, 1030), fill=(*CYAN, 72))
    gd.ellipse((360, 210, 980, 830), fill=(*GOLD, 24))
    glow = glow.filter(ImageFilter.GaussianBlur(105))
    return Image.alpha_composite(image.convert("RGBA"), glow)


def _draw_background_detail(image):
    """Add restrained, sharp designer details above the blurred colour field."""
    draw = ImageDraw.Draw(image)
    # Double fine frame, subtle metallic highlight and corner details.
    draw.rounded_rectangle(
        (22, 22, WIDTH - 22, HEIGHT - 22),
        radius=34,
        outline=(232, 193, 103, 205),
        width=2,
    )
    draw.rounded_rectangle(
        (34, 34, WIDTH - 34, HEIGHT - 34),
        radius=27,
        outline=(190, 215, 239, 85),
        width=1,
    )
    # Short luminous rules create a considered editorial layout.
    draw.line((82, 92, 245, 92), fill=(*CYAN, 210), width=3)
    draw.line((WIDTH - 245, HEIGHT - 92, WIDTH - 82, HEIGHT - 92),
              fill=(*GOLD, 205), width=3)
    return draw


def _fit_font(text, max_width, start_size=150, min_size=48):
    """Choose a font size that keeps the headline inside the safe area."""
    for size in range(start_size, min_size - 1, -2):
        font = _font(size, bold=True)
        box = font.getbbox(text)
        if box[2] - box[0] <= max_width:
            return font
    return _font(min_size, bold=True)


def _center_headline(draw, text, color=WHITE, y_center=330):
    headline = str(text or "UPDATE").strip().upper()
    headline = re.sub(r"\s+", " ", headline)
    font = _fit_font(headline, max_width=930)
    box = draw.textbbox((0, 0), headline, font=font, stroke_width=0)
    text_width = box[2] - box[0]
    text_height = box[3] - box[1]
    x = (WIDTH - text_width) / 2
    y = y_center - (text_height / 2) - box[1]

    # Very restrained shadow for separation; the foreground remains razor sharp.
    draw.text((x + 3, y + 5), headline, font=font,
              fill=(0, 8, 20, 155), stroke_width=1,
              stroke_fill=(0, 8, 20, 100))
    draw.text((x, y), headline, font=font, fill=color,
              stroke_width=0)


def _draw_watermark(draw):
    """Low-key brand signature; deliberately secondary to the headline."""
    font = _font(21, bold=True)
    label = BRAND
    box = draw.textbbox((0, 0), label, font=font)
    x = (WIDTH - (box[2] - box[0])) / 2
    draw.text((x, HEIGHT - 79), label, font=font,
              fill=(224, 236, 249, 145))


def _render_card(headline, filename, accent=WHITE):
    image = _gradient_background()
    draw = _draw_background_detail(image)
    _center_headline(draw, headline, color=accent, y_center=326)
    _draw_watermark(draw)
    return _finish(image.convert("RGB"), filename)


def _finish(image, filename):
    """Return an in-memory PNG compatible with Telegram sendPhoto callers."""
    output = BytesIO()
    output.name = filename
    image.save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


def generate_signal_card(pair_or_title, direction_or_sub, session_text=BRAND, is_update=False):
    """Generate a direction-only BUY/SELL card; pair details stay in caption."""
    direction = str(direction_or_sub or "").strip().upper()
    if direction not in {"BUY", "SELL"}:
        # Preserve compatibility while preventing accidental verbose card text.
        direction = "BUY" if "BUY" in direction else "SELL" if "SELL" in direction else "SIGNAL"
    accent = BUY if direction == "BUY" else SELL if direction == "SELL" else WHITE
    return _render_card(direction, "jay_crypto_trend_signal.png", accent=accent)


def generate_market_brief_card(title="NEWS UPDATE", subtitle=""):
    """Generate a minimal news card containing only the NEWS UPDATE heading."""
    # The old subtitle argument remains accepted for caller compatibility,
    # but is intentionally not printed on the artwork.
    return _render_card("NEWS UPDATE", "jay_crypto_news_update.png", accent=WHITE)


def _tracker_heading(title):
    value = str(title or "DAILY TRACKER").upper()
    if "YEAR" in value:
        return "YEARLY TRACKER"
    if "MONTH" in value:
        return "MONTHLY TRACKER"
    if "WEEK" in value:
        return "WEEKLY TRACKER"
    if "DAY" in value or "DAILY" in value:
        return "DAILY TRACKER"
    if "TRACKER" in value:
        return value
    return f"{value} TRACKER".strip()


def generate_performance_card(title, win_rate="", total_pips="", total_trades="", wins="", losses=""):
    """Generate a tracker title card; all performance figures stay in caption."""
    # Keep the legacy parameters so existing callers do not break.
    heading = _tracker_heading(title)
    return _render_card(heading, "jay_crypto_tracker.png", accent=GOLD)


# Explicit aliases for newer call sites; legacy names above remain supported.
def generate_news_card(title="NEWS UPDATE"):
    return generate_market_brief_card(title=title)


def generate_tracker_card(period="DAILY"):
    return generate_performance_card(f"{period} TRACKER")
