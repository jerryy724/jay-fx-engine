"""Premium JAY CRYPTO TREND artwork generation."""
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

BRAND = "JAY CRYPTO TREND"
NAVY = "#07172B"
GOLD = "#D8B65C"
IVORY = "#F8F4E9"
MUTED = "#AAB7C8"


def _font(size, bold=False):
    names = (["DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"] if bold
             else ["DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"])
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _center(draw, text, y, font, fill, width=1200):
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (box[2] - box[0])) / 2, y), text, font=font, fill=fill)


def _finish(image, filename):
    bio = BytesIO()
    bio.name = filename
    image.save(bio, "PNG", optimize=True)
    bio.seek(0)
    return bio


def generate_signal_card(pair_or_title, direction_or_sub, session_text=BRAND, is_update=False):
    """Only the BUY/SELL direction appears as the main card content."""
    width, height = 1200, 675
    image = Image.new("RGB", (width, height), NAVY)
    draw = ImageDraw.Draw(image)
    direction = str(direction_or_sub).upper().strip()
    accent = "#28D7A0" if direction == "BUY" else "#FF6474"
    draw.rounded_rectangle((18, 18, width-18, height-18), radius=34, outline=GOLD, width=5)
    draw.rounded_rectangle((31, 31, width-31, height-31), radius=27, outline="#6F5A2A", width=2)
    _center(draw, BRAND, 70, _font(38, True), GOLD)
    draw.line((260, 132, 940, 132), fill="#8E7438", width=2)
    _center(draw, direction, 240, _font(116, True), accent)
    draw.text((65, 570), BRAND, font=_font(27, True), fill="#34445A")
    draw.text((850, 570), BRAND, font=_font(27, True), fill="#34445A")
    return _finish(image, "jay_crypto_trend_signal.png")


def generate_market_brief_card(title="LIVE CRYPTO MARKET BRIEF", subtitle="BTC  •  ETH  •  24/7 MARKET"):
    width, height = 1200, 675
    image = Image.new("RGB", (width, height), NAVY)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 18, width-18, height-18), radius=34, outline=GOLD, width=5)
    draw.rounded_rectangle((31, 31, width-31, height-31), radius=27, outline="#6F5A2A", width=2)
    _center(draw, BRAND, 75, _font(38, True), GOLD)
    draw.line((220, 145, 980, 145), fill="#8E7438", width=2)
    _center(draw, title.upper(), 235, _font(62, True), IVORY)
    _center(draw, subtitle.upper(), 340, _font(28, False), GOLD)
    _center(draw, "LIVE MARKET DATA & HEADLINES", 485, _font(24, True), MUTED)
    _center(draw, BRAND, 570, _font(25, True), "#34445A")
    return _finish(image, "jay_crypto_market_brief.png")


def generate_performance_card(title, win_rate="", total_pips="", total_trades="", wins="", losses=""):
    """Gold title card; statistics belong in the Telegram caption."""
    width, height = 1200, 675
    image = Image.new("RGB", (width, height), NAVY)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 18, width-18, height-18), radius=34, outline=GOLD, width=5)
    draw.rounded_rectangle((31, 31, width-31, height-31), radius=27, outline="#6F5A2A", width=2)
    _center(draw, BRAND, 75, _font(38, True), GOLD)
    _center(draw, str(title).upper(), 260, _font(66, True), GOLD)
    _center(draw, BRAND, 570, _font(25, True), "#34445A")
    return _finish(image, "jay_crypto_tracker.png")
