"""Settings from the environment, and the default player address."""

from __future__ import annotations

import math
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST = "fpp.local"
DEFAULT_TIMEOUT = 10.0


def host_from_networks(show_dir: Path) -> str | None:
    """The IP of the controller whose Vendor is FPP in xlights_networks.xml."""
    path = show_dir / "xlights_networks.xml"
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    for ctl in root.iter("Controller"):
        if ctl.get("Vendor") == "FPP" and ctl.get("IP"):
            return ctl.get("IP")
    return None


@dataclass(frozen=True)
class Settings:
    host: str
    show_dir: Path | None
    timeout: float
    host_explicit: bool = False  # FPP_HOST was set in the environment

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        show = Path(env["FPP_SHOW_DIR"]).expanduser() if env.get("FPP_SHOW_DIR") else None
        host = env.get("FPP_HOST") or (host_from_networks(show) if show else None) or DEFAULT_HOST
        try:
            timeout = float(env.get("FPP_TIMEOUT") or DEFAULT_TIMEOUT)
        except ValueError:
            timeout = DEFAULT_TIMEOUT
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = DEFAULT_TIMEOUT
        return cls(
            host=host, show_dir=show, timeout=timeout, host_explicit=bool(env.get("FPP_HOST"))
        )


def show_folder() -> Path | None:
    """The xLights show folder named by FPP_SHOW_DIR, or None when it is not set."""
    return Settings.from_env().show_dir
