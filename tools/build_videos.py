"""
Korean cutscene subtitles.

The game's cutscenes (videos/video.vv*) are plain Matroska files with soft ASS subtitle tracks.
This module builds a Korean .ass per video from the English template (same timings/styles)
and ADDS it as a new subtitle track (language "kor", name "Korean") with mkvmerge.
The Korean (ZH-HANS) slot selects it through lang_ISOTable["ZH-HANS"] = "kor" (see build_patch.LUA_PATCHES).
Original tracks are kept; removing the patch strips only the Korean track again.

CLI:
  python build_videos.py --check                         # validate translations only
  python build_videos.py --game-dir "<game folder>"      # add Korean tracks in place
  python build_videos.py --game-dir "<game folder>" --remove
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Callable, Dict, List, Tuple

from build_patch import (
    DEFAULT_GLOSSARY,
    REPO,
    check_glossary_warnings,
    extract_br_count,
    load_glossary_rules,
)

DEFAULT_VIDEOS_MAP = REPO / "data" / "videos_map.json"
DEFAULT_SUBS_ZIP = REPO / "data" / "video_subs.zip"
DEFAULT_INPUT_DIR = REPO / "translations"

KO_TRACK_LANG = "kor"
KO_TRACK_NAME = "Korean"

ASS_TAG_RE = re.compile(r"\{\\[^}]+\}")
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def find_mkvmerge(extra_dirs: List[Path] = ()) -> Path | None:
    names = ["mkvmerge.exe", "mkvmerge"]
    for d in list(extra_dirs) + [
        Path(r"C:\Program Files\MKVToolNix"),
        Path("/Applications/MKVToolNix.app/Contents/MacOS"),
        # apps started from Finder don't get Homebrew on PATH
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]:
        for n in names:
            if (d / n).is_file():
                return d / n
    found = shutil.which("mkvmerge")
    return Path(found) if found else None


def load_video_translations(input_dir: Path, keys_meta: Dict, glossary_rules=None) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """Read every JSON with VID_ keys; returns (ko_by_key, issues). json/tag issues are fatal."""
    issues: Dict[str, List[str]] = {k: [] for k in ("json", "tag", "br", "glossary", "empty")}
    ko_by_key: Dict[str, str] = {}
    for path in sorted(input_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            if path.name.startswith("chunk_vid"):
                issues["json"].append(f"[{path.name}] JSON 구문 오류: {exc}")
            continue
        if not isinstance(data, list) or not any(
            isinstance(x, dict) and str(x.get("key", "")).startswith("VID_") for x in data
        ):
            continue
        for line_no, item in enumerate(data, start=1):
            key = item.get("key", "") if isinstance(item, dict) else ""
            if key not in keys_meta:
                continue
            ko = item.get("ko", "")
            if not isinstance(ko, str):
                issues["json"].append(f"[{path.name} #{line_no} {key}] 'ko'가 문자열이 아닙니다.")
                continue
            en = keys_meta[key]["en"]
            if not ko.strip():
                issues["empty"].append(f"[{path.name} #{line_no} {key}] 빈 번역: {en[:60]}")
                continue
            if sorted(ASS_TAG_RE.findall(en)) != sorted(ASS_TAG_RE.findall(ko)):
                issues["tag"].append(f"[{path.name} #{line_no} {key}] ASS 태그 불일치")
                continue
            if extract_br_count(en) != extract_br_count(ko):
                issues["br"].append(f"[{path.name} #{line_no} {key}] <br/> 개수 불일치")
            if glossary_rules:
                gw = check_glossary_warnings(en, ko, glossary_rules)
                if gw:
                    issues["glossary"].append(f"[{path.name} #{line_no} {key}] 용어집 불일치: {', '.join(gw)}")
            ko_by_key[key] = ko
    return ko_by_key, issues


def build_korean_ass(eng_ass_text: str, line_overrides: Dict[int, str]) -> str:
    """Korean .ass from the English .ass (exact timestamps & styles), replacing Dialogue text by line number."""
    out_lines: List[str] = []
    for idx, raw_line in enumerate(eng_ass_text.splitlines()):
        if idx in line_overrides and raw_line.startswith("Dialogue:"):
            parts = raw_line[len("Dialogue:"):].lstrip().split(",", 9)
            if len(parts) == 10:
                ko = BR_RE.sub(r"\\N", line_overrides[idx].replace("\r\n", "\n").replace("\n", "<br/>"))
                out_lines.append("Dialogue: " + ",".join(parts[:9]) + "," + ko)
                continue
        out_lines.append(raw_line)
    return "\n".join(out_lines) + "\n"


def build_ass_files(vmap: Dict, ko_by_key: Dict[str, str], subs_zip: Path, out_dir: Path) -> Dict[str, Path]:
    """Write <video>_ko.ass for every video with translated lines; returns {video file: ass path}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    result: Dict[str, Path] = {}
    with zipfile.ZipFile(subs_zip) as zf:
        for vfile, vinfo in vmap["videos"].items():
            overrides = {
                vmap["keys"][k]["ass_line_no"]: ko_by_key[k] for k in vinfo["keys"] if k in ko_by_key
            }
            if not overrides:
                continue
            # template is the English track, or the Chinese one when a video has no English track
            template = PureWindowsPath(vinfo["eng_ass"]).name
            eng = zf.read(template).decode("utf-8-sig", errors="replace")
            ass = out_dir / f"{vfile}_ko.ass"
            ass.write_text(build_korean_ass(eng, overrides), encoding="utf-8-sig")
            result[vfile] = ass
    return result


def _run(cmd: List[str]) -> subprocess.CompletedProcess:
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no console flashing from the GUI
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def korean_track_ids(mkvmerge: Path, video: Path) -> List[int]:
    res = _run([str(mkvmerge), "-J", str(video)])
    if res.returncode != 0:
        raise RuntimeError(f"{video.name}: mkvmerge -J 실패\n{res.stdout}{res.stderr}")
    info = json.loads(res.stdout)
    return [
        t["id"] for t in info.get("tracks", [])
        if t.get("type") == "subtitles"
        and (t.get("properties", {}).get("language") == KO_TRACK_LANG
             or t.get("properties", {}).get("track_name") == KO_TRACK_NAME)
    ]


def _remux_in_place(mkvmerge: Path, video: Path, args: List[str]) -> None:
    """mkvmerge into a temp file next to the video, then atomically replace it."""
    tmp = video.with_name(video.name + ".ko-tmp")
    try:
        res = _run([str(mkvmerge), "-q", "-o", str(tmp)] + args)
        if res.returncode not in (0, 1):  # 0=ok, 1=warnings, 2=error
            raise RuntimeError(f"{video.name}: mkvmerge 실패\n{res.stdout}{res.stderr}")
        tmp.replace(video)
    finally:
        if tmp.exists():
            tmp.unlink()


def add_korean_track(mkvmerge: Path, video: Path, ass: Path) -> bool:
    """Add the Korean subtitle track unless one is already there. Returns True if changed."""
    if korean_track_ids(mkvmerge, video):
        return False
    _remux_in_place(mkvmerge, video, [
        str(video),
        "--language", f"0:{KO_TRACK_LANG}",
        "--track-name", f"0:{KO_TRACK_NAME}",
        "--default-track-flag", "0:no",
        "--forced-display-flag", "0:no",
        str(ass),
    ])
    return True


def remove_korean_track(mkvmerge: Path, video: Path) -> bool:
    ids = korean_track_ids(mkvmerge, video)
    if not ids:
        return False
    _remux_in_place(mkvmerge, video, ["--subtitle-tracks", "!" + ",".join(map(str, ids)), str(video)])
    return True


def patch_videos(
    game_dir: Path,
    mkvmerge: Path,
    remove: bool = False,
    videos_map: Path = DEFAULT_VIDEOS_MAP,
    subs_zip: Path = DEFAULT_SUBS_ZIP,
    input_dir: Path = DEFAULT_INPUT_DIR,
    progress: Callable[[int, int, str], None] = lambda i, n, name: None,
) -> int:
    """Add (or remove) Korean tracks for every translated cutscene in game_dir/videos. Returns videos changed."""
    vmap = json.loads(videos_map.read_text(encoding="utf-8"))
    vid_dir = game_dir / "videos"
    changed = 0
    if remove:
        names = list(vmap["videos"])
        for i, vfile in enumerate(names):
            progress(i, len(names), vfile)
            if (vid_dir / vfile).exists() and remove_korean_track(mkvmerge, vid_dir / vfile):
                changed += 1
        return changed

    ko_by_key, issues = load_video_translations(input_dir, vmap["keys"])
    if issues["json"] or issues["tag"]:
        raise RuntimeError("컷신 번역 파일 오류:\n" + "\n".join(issues["json"] + issues["tag"]))
    with tempfile.TemporaryDirectory() as td:
        ass_files = build_ass_files(vmap, ko_by_key, subs_zip, Path(td))
        for i, (vfile, ass) in enumerate(sorted(ass_files.items())):
            progress(i, len(ass_files), vfile)
            video = vid_dir / vfile
            if not video.exists():
                raise FileNotFoundError(f"컷신 영상이 없습니다: {video}")
            if add_korean_track(mkvmerge, video, ass):
                changed += 1
    return changed


def main() -> int:
    ap = argparse.ArgumentParser(description="Add/remove Korean cutscene subtitle tracks")
    ap.add_argument("--game-dir", type=Path)
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--check", action="store_true", help="Only validate the translations")
    args = ap.parse_args()

    vmap = json.loads(DEFAULT_VIDEOS_MAP.read_text(encoding="utf-8"))
    ko_by_key, issues = load_video_translations(DEFAULT_INPUT_DIR, vmap["keys"], load_glossary_rules(DEFAULT_GLOSSARY))
    print(f"컷신 자막 번역: {len(ko_by_key):,} / {len(vmap['keys']):,}줄")
    for k, v in issues.items():
        print(f"  {k}: {len(v)}건")
        for msg in v[:10]:
            print("    " + msg)
    if issues["json"] or issues["tag"]:
        return 2
    if args.check:
        return 0
    if not args.game_dir:
        ap.error("--game-dir 가 필요합니다")
    mkvmerge = find_mkvmerge()
    if not mkvmerge:
        print("[오류] mkvmerge(MKVToolNix)를 찾을 수 없습니다.")
        return 1
    n = patch_videos(args.game_dir, mkvmerge, remove=args.remove,
                     progress=lambda i, t, name: print(f"[{i + 1}/{t}] {name}"))
    print(f"완료: 영상 {n}개 변경")
    return 0


if __name__ == "__main__":
    sys.exit(main())
