"""Post stage: contact sheet, provenance JSON, and the turntable MP4."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SHEET_WIDTH = 2400
PAD = 40
BG = (250, 250, 250)
INK = (30, 30, 30)
MUTED = (110, 110, 110)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def on_white(img: Image.Image) -> Image.Image:
    """An RGB copy of `img`, with any transparency composited over white (straight alpha)."""
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(white, rgba).convert("RGB")
    return img.convert("RGB")


def contact_sheet(
    views: Sequence[tuple[str, Path]],
    out_path: Path,
    *,
    student: str,
    date: str,
    legend: Sequence[dict[str, Any]],
    title: str = "",
) -> Path:
    """All views in a grid, with the student's name, the date, and a material legend."""
    if not views:
        raise ValueError("no views to put on the contact sheet")
    # Transparent stills go on white here; the full PNGs keep their alpha.
    images = []
    for label, p in views:
        with Image.open(p) as im:
            images.append((label, on_white(im)))
    cols = 1 if len(images) == 1 else 2 if len(images) <= 4 else 3
    rows = (len(images) + cols - 1) // cols
    cell_w = (SHEET_WIDTH - PAD * (cols + 1)) // cols
    aspect = images[0][1].height / images[0][1].width
    cell_h = int(cell_w * aspect)
    label_h = 44
    header_h = 140
    swatch = 36
    legend_cols = 3
    legend_rows = (len(legend) + legend_cols - 1) // legend_cols
    legend_h = 70 + legend_rows * (swatch + 16) if legend else 0
    height = header_h + rows * (cell_h + label_h + PAD) + legend_h + PAD

    sheet = Image.new("RGB", (SHEET_WIDTH, height), BG)
    draw = ImageDraw.Draw(sheet)
    draw.text((PAD, 30), student, fill=INK, font=_font(56))
    draw.text((PAD, 98), f"{date}   {title}".rstrip(), fill=MUTED, font=_font(30))

    y0 = header_h
    for i, (label, img) in enumerate(images):
        r, c = divmod(i, cols)
        x = PAD + c * (cell_w + PAD)
        y = y0 + r * (cell_h + label_h + PAD)
        sheet.paste(img.resize((cell_w, cell_h), Image.Resampling.LANCZOS), (x, y))
        draw.text((x, y + cell_h + 8), label, fill=MUTED, font=_font(28))

    if legend:
        ly = y0 + rows * (cell_h + label_h + PAD)
        draw.text((PAD, ly), "Materials", fill=INK, font=_font(36))
        col_w = (SHEET_WIDTH - 2 * PAD) // legend_cols
        for i, item in enumerate(legend):
            r, c = divmod(i, legend_cols)
            x = PAD + c * col_w
            y = ly + 60 + r * (swatch + 16)
            rgb = tuple(int(v) for v in item["rgb"])
            draw.rectangle((x, y, x + swatch, y + swatch), fill=rgb, outline=MUTED)
            draw.text((x + swatch + 14, y + 4), str(item["label"]), fill=INK, font=_font(26))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "PNG")
    return out_path


def write_provenance(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return path


class EncodeError(RuntimeError):
    pass


def encode_turntable(
    ffmpeg: str,
    frames_dir: Path,
    out_path: Path,
    *,
    fps: int,
    expected_frames: int,
    log_path: Path,
    timeout: float = 600,
    delete_frames: bool = True,
) -> Path:
    """PNG sequence to H.264 yuv420p MP4 that QuickTime and Safari play. Frames go after a good encode."""
    frames = sorted(frames_dir.glob("frame_*.png"))
    if len(frames) != expected_frames:
        raise EncodeError(f"expected {expected_frames} turntable frames, found {len(frames)}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".part.mp4")
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-framerate",
        str(fps),
        "-i",
        str(frames_dir / "frame_%04d.png"),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-vf",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-crf",
        "18",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    with log_path.open("a", encoding="utf-8") as log:
        log.write("$ " + " ".join(cmd) + "\n")
        log.flush()
        try:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise EncodeError(f"ffmpeg timed out; see {log_path}") from e
    if proc.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        raise EncodeError(f"ffmpeg failed (exit {proc.returncode}); frames kept; see {log_path}")
    tmp.replace(out_path)
    if delete_frames:
        shutil.rmtree(frames_dir)
    return out_path
