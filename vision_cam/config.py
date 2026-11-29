"""Configuration for the isolated JARVIS Multimodal Vision & HCI module."""

from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()


def _parse_camera_source(raw: str) -> int | str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return 0
    if cleaned.isdigit():
        return int(cleaned)
    return cleaned


CAMERA_ENABLED: bool = os.getenv("JARVIS_CAMERA_ENABLED", "false").lower() in ("true", "1", "yes")
CAMERA_SOURCE: int | str = _parse_camera_source(
    os.getenv("JARVIS_CAMERA_SOURCE") or os.getenv("JARVIS_CAMERA_INDEX", "0")
)
CAMERA_WIDTH: int = int(os.getenv("JARVIS_CAMERA_WIDTH", "640"))
CAMERA_HEIGHT: int = int(os.getenv("JARVIS_CAMERA_HEIGHT", "480"))
CAMERA_FPS: int = int(os.getenv("JARVIS_CAMERA_FPS", "15"))
CAMERA_MIRROR: bool = os.getenv("JARVIS_CAMERA_MIRROR", "false").lower() in ("true", "1", "yes")
CAMERA_ENHANCE: bool = os.getenv("JARVIS_CAMERA_ENHANCE", "true").lower() in ("true", "1", "yes")

GESTURE_COOLDOWN_SEC: float = float(os.getenv("JARVIS_GESTURE_COOLDOWN_SEC", "0.4"))
FUSION_WINDOW_SEC: float = float(os.getenv("JARVIS_FUSION_WINDOW_SEC", "2.5"))
