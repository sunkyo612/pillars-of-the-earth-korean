"""
The Pillars of the Earth 한글패치 설치 프로그램 (Windows / macOS / Linux)

- Finds the game automatically (Steam libraries, GOG), or lets the user pick the folder.
- Builds the patched data.vis from the user's OWN original data.vis (no game data is shipped).
- Adds Korean as a new language; all original languages stay.
- Optionally adds Korean cutscene subtitle tracks (needs the bundled mkvmerge).
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

if getattr(sys, "frozen", False):
    ROOT = Path(sys._MEIPASS)
else:
    ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_patch  # noqa: E402
import build_videos  # noqa: E402

APP_TITLE = "The Pillars of the Earth 한글패치"
GAME_FOLDER = "The Pillars of the Earth"
BACKUP_SUFFIX = ".ko-backup"


# ---------------------------------------------------------------- game discovery
def steam_roots() -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except OSError:
            pass
        roots += [Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Program Files\Steam")]
    elif sys.platform == "darwin":
        roots.append(home / "Library/Application Support/Steam")
    else:
        roots += [
            home / ".steam/steam",
            home / ".local/share/Steam",
            home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        ]
    return roots


def steam_libraries() -> list[Path]:
    libs: list[Path] = []
    for root in steam_roots():
        libs.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    return libs


def candidate_dirs() -> list[Path]:
    dirs = [lib / "steamapps" / "common" / GAME_FOLDER for lib in steam_libraries()]
    if sys.platform == "win32":
        dirs += [
            Path(r"C:\GOG Games") / GAME_FOLDER,
            Path(r"C:\Program Files (x86)\GOG Galaxy\Games") / GAME_FOLDER,
        ]
    elif sys.platform == "darwin":
        dirs += [Path("/Applications") / f"{GAME_FOLDER}.app", Path.home() / "Applications" / f"{GAME_FOLDER}.app"]
    else:
        dirs += [Path.home() / "GOG Games" / GAME_FOLDER]
    return dirs


def find_data_vis(folder: Path) -> Path | None:
    """data.vis directly in folder, or anywhere below it (e.g. inside a macOS .app bundle)."""
    if (folder / "data.vis").is_file():
        return folder / "data.vis"
    try:
        for p in folder.rglob("data.vis"):
            if p.is_file():
                return p
    except OSError:
        pass
    return None


def auto_detect() -> Path | None:
    for d in candidate_dirs():
        if d.is_dir():
            vis = find_data_vis(d)
            if vis:
                return vis
    return None


def bundled_mkvmerge() -> Path | None:
    return build_videos.find_mkvmerge([ROOT / "bin"])


# ---------------------------------------------------------------- patch / restore
def apply_patch(vis: Path, with_videos: bool, log, progress) -> None:
    backup = vis.with_name(vis.name + BACKUP_SUFFIX)
    log("게임 파일 확인 중...")
    patched = build_patch.is_patched_vis(vis)
    if not patched:
        # the current file is an original (first install, or Steam updated/verified it)
        log("원본 data.vis 백업 중...")
        tmp = backup.with_name(backup.name + ".tmp")
        shutil.copy2(vis, tmp)
        os.replace(tmp, backup)
    elif not backup.is_file():
        raise RuntimeError(
            "이미 패치된 data.vis인데 원본 백업이 없습니다.\n"
            "Steam에서 '게임 파일 무결성 확인'으로 원본을 받은 뒤 다시 실행해 주세요."
        )

    log("한글패치 data.vis 만드는 중... (1분 정도 걸립니다)")
    progress(None)
    out = vis.with_name(vis.name + ".ko-new")
    with tempfile.TemporaryDirectory() as td:
        rc = build_patch.build_patch(
            backup_vis=backup,
            dedup_map_path=ROOT / "data" / "dedup_map.json",
            docs_map_path=ROOT / "data" / "docs_map.json",
            glossary_path=ROOT / "docs" / "glossary.json",
            input_dir=ROOT / "translations",
            out_vis=out,
            report_path=Path(td) / "report.txt",
        )
    if rc != 0:
        out.unlink(missing_ok=True)
        raise RuntimeError(f"패치 빌드 실패 (코드 {rc})")
    os.replace(out, vis)
    log("data.vis 적용 완료")

    if with_videos:
        patch_videos(vis.parent, remove=False, log=log, progress=progress)


def restore(vis: Path, with_videos: bool, log, progress) -> None:
    backup = vis.with_name(vis.name + BACKUP_SUFFIX)
    if backup.is_file():
        os.replace(backup, vis)
        log("원본 data.vis 복구 완료")
    elif build_patch.is_patched_vis(vis):
        raise RuntimeError("원본 백업이 없습니다. Steam에서 '게임 파일 무결성 확인'으로 복구해 주세요.")
    else:
        log("data.vis는 이미 원본입니다")
    if with_videos:
        patch_videos(vis.parent, remove=True, log=log, progress=progress)


def patch_videos(game_dir: Path, remove: bool, log, progress) -> None:
    mkv = bundled_mkvmerge()
    if not mkv:
        log("mkvmerge가 없어 컷신 자막은 건너뜁니다")
        return
    if not (game_dir / "videos").is_dir():
        log("videos 폴더가 없어 컷신 자막은 건너뜁니다")
        return
    log("컷신 자막 " + ("제거" if remove else "추가") + " 중... (몇 분 걸릴 수 있습니다)")
    n = build_videos.patch_videos(
        game_dir,
        mkv,
        remove=remove,
        videos_map=ROOT / "data" / "videos_map.json",
        subs_zip=ROOT / "data" / "video_subs.zip",
        input_dir=ROOT / "translations",
        progress=lambda i, total, name: progress(i / max(total, 1)),
    )
    log(f"컷신 영상 {n}개 처리 완료")


def friendly_error(exc: BaseException) -> str:
    if isinstance(exc, PermissionError):
        return "파일에 쓸 수 없습니다. 게임을 종료했는지 확인하고, 필요하면 관리자 권한으로 실행해 주세요.\n" + str(exc)
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "디스크 공간이 부족합니다. (원본 백업용으로 약 200MB가 필요합니다)"
    return str(exc)


# ---------------------------------------------------------------- GUI
def main() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(APP_TITLE)
    root.resizable(False, False)
    frm = ttk.Frame(root, padding=16)
    frm.grid()

    ttk.Label(frm, text=APP_TITLE, font=("", 15, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(frm, text="언어 목록의 简体中文 자리에 '한국어'를 넣습니다. 다른 언어는 그대로 남습니다.").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(2, 12)
    )

    ttk.Label(frm, text="data.vis 위치").grid(row=2, column=0, sticky="w")
    path_var = tk.StringVar()
    ttk.Entry(frm, textvariable=path_var, width=58, state="readonly").grid(row=3, column=0, columnspan=2, sticky="we")

    def browse():
        d = filedialog.askdirectory(title="게임 설치 폴더를 선택하세요")
        if not d:
            return
        vis = find_data_vis(Path(d))
        if vis:
            path_var.set(str(vis))
            log(f"선택됨: {vis}")
        else:
            messagebox.showerror(APP_TITLE, "선택한 폴더에서 data.vis를 찾지 못했습니다.\n게임이 설치된 폴더를 선택해 주세요.")

    browse_btn = ttk.Button(frm, text="폴더 선택...", command=browse)
    browse_btn.grid(row=3, column=2, padx=(6, 0))

    has_mkv = bundled_mkvmerge() is not None
    video_var = tk.BooleanVar(value=has_mkv)
    ttk.Checkbutton(
        frm, text="컷신 영상 자막도 한국어로 (몇 분 더 걸립니다)", variable=video_var,
        state="normal" if has_mkv else "disabled",
    ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

    bar = ttk.Progressbar(frm, length=460, mode="determinate")
    bar.grid(row=5, column=0, columnspan=3, sticky="we", pady=(12, 6))
    logbox = tk.Text(frm, width=64, height=9, state="disabled", relief="flat")
    logbox.grid(row=6, column=0, columnspan=3)

    apply_btn = ttk.Button(frm, text="한글패치 적용")
    restore_btn = ttk.Button(frm, text="원래대로 복구")
    apply_btn.grid(row=7, column=1, sticky="e", pady=(10, 0))
    restore_btn.grid(row=7, column=2, sticky="e", pady=(10, 0), padx=(6, 0))

    events: queue.Queue = queue.Queue()

    def log(msg):
        events.put(("log", msg))

    def progress(frac):
        events.put(("progress", frac))

    def run(job, done_msg):
        vis = Path(path_var.get()) if path_var.get() else None
        if not vis or not vis.is_file():
            messagebox.showwarning(APP_TITLE, "먼저 게임 폴더를 선택해 주세요.")
            return
        for b in (apply_btn, restore_btn, browse_btn):
            b.state(["disabled"])

        def worker():
            try:
                job(vis, video_var.get(), log, progress)
                events.put(("done", done_msg))
            except BaseException as exc:  # report everything to the user instead of dying silently
                traceback.print_exc()
                events.put(("error", friendly_error(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def poll():
        try:
            while True:
                kind, val = events.get_nowait()
                if kind == "log":
                    logbox.configure(state="normal")
                    logbox.insert("end", val + "\n")
                    logbox.see("end")
                    logbox.configure(state="disabled")
                elif kind == "progress":
                    if val is None:
                        bar.configure(mode="indeterminate")
                        bar.start(12)
                    else:
                        bar.stop()
                        bar.configure(mode="determinate", value=val * 100)
                else:
                    bar.stop()
                    bar.configure(mode="determinate", value=100 if kind == "done" else 0)
                    if kind == "done":
                        # finished: leave only a close button
                        restore_btn.grid_remove()
                        apply_btn.grid_configure(column=2)
                        apply_btn.configure(text="닫기", command=root.destroy)
                        apply_btn.state(["!disabled"])
                        messagebox.showinfo(APP_TITLE, val)
                    else:
                        for b in (apply_btn, restore_btn, browse_btn):
                            b.state(["!disabled"])
                        messagebox.showerror(APP_TITLE, val)
        except queue.Empty:
            pass
        root.after(100, poll)

    apply_btn.configure(command=lambda: run(
        apply_patch, "한글패치를 적용했습니다!\n게임 옵션 > 언어 > 자막에서 '한국어'를 선택하세요."))
    restore_btn.configure(command=lambda: run(restore, "원래대로 복구했습니다."))

    vis = auto_detect()
    if vis:
        path_var.set(str(vis))
        log(f"게임을 찾았습니다: {vis}")
    else:
        log("게임을 자동으로 찾지 못했습니다. [폴더 선택...]으로 게임 폴더를 골라 주세요.")
    if not has_mkv:
        log("(컷신 자막을 넣으려면 MKVToolNix를 설치한 뒤 다시 실행하세요: https://mkvtoolnix.download)")

    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
