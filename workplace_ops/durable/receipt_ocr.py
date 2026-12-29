"""Local OCR for fictional, printed receipts. No image or free text leaves this process tree."""
from datetime import date
from io import BytesIO
import os
import re
import subprocess
from threading import BoundedSemaphore
from time import monotonic
from unicodedata import normalize

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..expense_api import Claim

MAX_BYTES = 4 * 1024 * 1024
FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}
_SLOTS = BoundedSemaphore(2)
_LABEL = re.compile(
    r"^(?P<label>vendor|merchant|store|receipt(?:\s*(?:number|no\.?|id|ref(?:erence)?))?"
    r"|(?:purchase |transaction )?date|(?:grand )?total(?: due)?|amount(?: paid)?)"
    r"(?:\s*[:#]\s*|\s+)(?P<value>.+)$", re.I)
_MONEY = re.compile(r"(?:(JPY|¥)\s*)?([0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{3}){1,2})(?:\s*(JPY|円))?", re.I)


class ScanUnavailable(Exception):
    pass


def extract(text):
    """Keep one unambiguous value per label. Never guess missing digits or dates."""
    candidates = {k: [] for k in ("vendor", "receipt", "purchase_date", "yen")}
    for line in normalize("NFKC", text).splitlines():
        match = _LABEL.fullmatch(" ".join(line.split()))
        if not match:
            continue
        label, value = match["label"].lower(), match["value"].strip()
        parsed = None
        if label in {"vendor", "merchant", "store"}:
            key = "vendor"
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 .&'-]{1,63}", value):
                parsed = Claim.normalize_vendor(value)
        elif label.startswith("receipt"):
            key = "receipt"
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 -]{0,39}", value):
                parsed = Claim.normalize_reference(value)
        elif label.endswith("date"):
            key = "purchase_date"
            try:
                if re.fullmatch(r"[0-9]{4}[-/][0-9]{2}[-/][0-9]{2}", value):
                    parsed = date.fromisoformat(value.replace("/", "-")).isoformat()
            except ValueError:
                pass
        else:
            key = "yen"
            money = _MONEY.fullmatch(value)
            if money and (money[1] or money[3]):
                amount = int(money[2].replace(",", ""))
                if 1 <= amount <= 10_000_000:
                    parsed = amount
        candidates[key].append(parsed)
    return {key: values[0] if len(values) == 1 else None for key, values in candidates.items()}


def _raster(data, mime):
    if not data or len(data) > MAX_BYTES or mime not in FORMATS:
        raise ValueError("Choose a PNG or JPEG up to 4 MiB.")
    try:
        with Image.open(BytesIO(data), formats=[FORMATS[mime]]) as source:
            w, h = source.size
            if w * h > 12_000_000 or max(w, h) > 6000 or getattr(source, "n_frames", 1) != 1:
                raise ValueError
            image = ImageOps.exif_transpose(source)
            image.thumbnail((2600, 2600))
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            pixels = ImageOps.autocontrast(image.convert("L"))
            # Send only decoded grayscale pixels, without file metadata, to the OCR engine.
            return f"P5\n{pixels.width} {pixels.height}\n255\n".encode() + pixels.tobytes()
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, OverflowError) as exc:
        raise ValueError("Choose one readable PNG or JPEG up to 12 megapixels and 6000 px per side.") from exc


def scan(data, mime):
    if not _SLOTS.acquire(blocking=False):
        raise ScanUnavailable("Scanner busy. Please retry.")
    try:
        raster = _raster(data, mime)
        started = monotonic()
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--oem", "1", "--psm", "6"],
            input=raster, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=10, env={"PATH": os.environ["PATH"], "OMP_THREAD_LIMIT": "1"})
        fields = extract(result.stdout.decode("utf-8", errors="replace"))
        return {"fields": fields, "elapsed_ms": round((monotonic() - started) * 1000)}
    except (subprocess.SubprocessError, OSError) as exc:
        raise ScanUnavailable("Local OCR unavailable. Please retry the scan.") from exc
    finally:
        _SLOTS.release()


def sample():
    """A small printed fixture that follows the same upload and OCR path as a user image."""
    image = Image.new("L", (1050, 550), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=42)
    lines = ("TRAVEL RECEIPT", "Vendor: Sample Rail", "Receipt: RAIL-7284",
             "Date: 2026-12-15", "Total: JPY 6,800")
    for index, line in enumerate(lines):
        draw.text((80, 50 + index * 90), line, fill=15, font=font)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
