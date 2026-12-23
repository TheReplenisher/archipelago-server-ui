"""Archipelago's copy of its default files must not stop MultiServer: after an update, the
earlier container's copies can be out of reach (SELinux)."""

import os
import subprocess
import sys
from pathlib import Path

FAKE = """
import os, shutil
from pathlib import Path
here, user = Path(__file__).parent, Path(os.environ["XDG_DATA_HOME"]) / "Archipelago"
for folder in ("Players", "data/sprites", "data/lua"):  # as Utils.user_path() does
    shutil.copytree(os.path.join(here, folder), os.path.join(user, folder), dirs_exist_ok=True)
shutil.copytree(here / "other", user / "other")
print("Hosting game")
"""


def test_default_files_out_of_reach_do_not_stop_the_server(tmp_path: Path) -> None:
    archipelago, user = tmp_path / "archipelago", tmp_path / "ap" / "Archipelago"
    for folder in ("Players", "data/sprites", "data/lua", "other"):
        (archipelago / folder).mkdir(parents=True)
        (archipelago / folder / "file").write_text("x")
    (archipelago / "MultiServer.py").write_text(FAKE)
    locked = user / "Players"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        run = subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "apsui_server.multiserver", str(archipelago)],
            env=os.environ | {"XDG_DATA_HOME": str(tmp_path / "ap")},
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        locked.chmod(0o755)
    assert run.returncode == 0, run.stderr
    assert "Hosting game" in run.stdout
    assert not (user / "data").exists()
    assert (user / "other" / "file").read_text() == "x"  # any other copy still works
