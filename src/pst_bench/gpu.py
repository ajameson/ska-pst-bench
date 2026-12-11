"""Identify the GPU a benchmark runs on, to keep results from different systems apart."""

from __future__ import annotations

import re
import subprocess


def gpu_model(index: int) -> str | None:
    """Model name of CUDA device `index` as nvidia-smi reports it, or None if unavailable."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader", "-i", str(index)],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out.splitlines()[0].strip() if out else None


def dir_label(model: str) -> str:
    """Turn a GPU model name into a directory name.

    "NVIDIA L40" -> "L40", "NVIDIA GeForce RTX 4090" -> "GeForce_RTX_4090",
    "NVIDIA A100-SXM4-80GB" -> "A100-SXM4-80GB".
    """
    name = re.sub(r"^NVIDIA\s+", "", model.strip())
    # Anything that is awkward in a path (spaces, slashes, brackets) becomes "_"
    name = re.sub(r"[^A-Za-z0-9.+-]+", "_", name).strip("_")
    if not name:
        raise ValueError(f"cannot make a directory name from GPU model {model!r}")
    return name
