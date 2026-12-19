"""
End-to-end check of the patcher logic without the GUI, on a fake Steam install.

usage: python patcher/test_patcher.py ORIGINAL_data.vis
"""

import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def main(orig):
    with tempfile.TemporaryDirectory() as home:
        home = Path(home)
        os.environ["HOME"] = home.as_posix()  # Path.home() -> fake home (macOS/Linux)
        if sys.platform == "darwin":
            steam = home / "Library/Application Support/Steam"
        else:
            steam = home / ".local/share/Steam"
        lib = home / "OtherDrive" / "SteamLibrary"
        game = lib / "steamapps/common/The Pillars of the Earth"
        game.mkdir(parents=True)
        (steam / "steamapps").mkdir(parents=True)
        (steam / "steamapps/libraryfolders.vdf").write_text(
            f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{lib.as_posix()}"\n\t}}\n}}\n'
        )
        vis = game / "data.vis"
        shutil.copy2(orig, vis)
        want = sha(vis)

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import patcher
        import build_patch

        found = patcher.auto_detect()
        assert found == vis, found
        assert patcher.find_data_vis(lib) == vis

        noop = lambda *a: None
        patcher.apply_patch(vis, False, print, noop)
        assert build_patch.is_patched_vis(vis)
        assert sha(vis.with_name("data.vis.ko-backup")) == want
        first = sha(vis)

        patcher.apply_patch(vis, False, print, noop)  # re-apply builds from the backup again
        assert sha(vis) == first, "re-apply is not deterministic"

        patcher.restore(vis, False, print, noop)
        assert sha(vis) == want, "restore did not give back the original"
        assert not vis.with_name("data.vis.ko-backup").exists()
        print("OK: auto-detect, apply, re-apply, restore")


if __name__ == "__main__":
    main(sys.argv[1])
