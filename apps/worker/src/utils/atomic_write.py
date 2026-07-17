import os
from pathlib import Path


def write_atomic(path: str | Path, content: bytes) -> None:
    """Writes content atomically using a .part temporary file."""
    path = Path(path)
    part_path = path.with_suffix(path.suffix + ".part")
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path.write_bytes(content)
    os.replace(str(part_path), str(path))
