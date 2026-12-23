"""Runs Archipelago's MultiServer with the game's custom apworlds in place of the built-in
worlds they replace (#77):

    python -m apsui_server.multiserver <archipelago dir> <MultiServer arguments>

MultiServer imports every world when it loads the multidata, and would skip an apworld
whose game is built in. The built-ins are hidden first (apsui_worker.builtin_worlds), then
MultiServer.py runs as if started directly. With no replacement nothing is imported early.
"""

from __future__ import annotations

import os
import runpy
import shutil
import sys
from pathlib import Path
from typing import Any

DEFAULT_FOLDERS = ("Players", "data/sprites", "data/lua")
"""What Archipelago copies into its user folder each time it starts (Utils.user_path)."""


def skip_default_files(archipelago_dir: Path, user_dir: Path) -> None:
    """Keep Archipelago from copying its default files into the user folder.

    MultiServer has no use for them, and the copies keep the originals' extended attributes.
    With SELinux that includes a label only this container may use, so the container that
    replaces it in an update couldn't copy over them, and MultiServer didn't start."""
    skipped = {(archipelago_dir / f, user_dir / f) for f in DEFAULT_FOLDERS}
    copytree = shutil.copytree

    def copy_other_folders(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
        if (Path(src), Path(dst)) in skipped:
            return dst
        return copytree(src, dst, *args, **kwargs)

    shutil.copytree = copy_other_folders


def main() -> None:
    archipelago_dir = Path(sys.argv[1])
    sys.path.insert(0, str(archipelago_dir))
    user_dir = Path(os.environ["XDG_DATA_HOME"]) / "Archipelago"
    skip_default_files(archipelago_dir, user_dir)
    custom = user_dir / "worlds"
    if any(custom.glob("*.apworld")):
        from apsui_worker.builtin_worlds import load_worlds

        if hidden := load_worlds(custom, archipelago_dir):
            # Into the server log, so the admin's feed says so.
            print(f"Custom apworlds replace the built-in {', '.join(sorted(hidden))}", flush=True)
    script = archipelago_dir / "MultiServer.py"
    sys.argv = [str(script), *sys.argv[2:]]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
