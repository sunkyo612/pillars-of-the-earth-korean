"""
Extract English and Simplified Chinese (chi) ASS subtitle tracks from all
subtitled cutscene MKV videos in The Pillars of the Earth (videos\\video.vv*).

Outputs:
  - extracted/video_subs/<video>_eng.ass & <video>_chi.ass
  - extracted/videos_map.json
  - chunks/chunk_vid_01.json ... (around ~250 lines per chunk)
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Tuple

from vis_vbin import decompress_vbin, extract_vbin_from_vis

REPO = Path(__file__).resolve().parent.parent

MKVMERGE = Path(r"C:\Program Files\MKVToolNix\mkvmerge.exe")
MKVEXTRACT = Path(r"C:\Program Files\MKVToolNix\mkvextract.exe")
GAME_VID_DIR = Path(r"C:\Program Files (x86)\Steam\steamapps\common\The Pillars of the Earth\videos")
BACKUP_VIS = REPO / "backup" / "data.vis"

OUT_SUBS_DIR = REPO / "data" / "video_subs"
OUT_MAP = REPO / "data" / "videos_map.json"
CHUNKS_DIR = REPO / "work" / "chunks"

TARGET_CHUNK_SIZE = 250


def map_video_names_from_vbin() -> Dict[str, str]:
    """Find human-readable cutscene filenames for video.vvXXX from VBIN if present."""
    vbin_blob, _ = extract_vbin_from_vis(BACKUP_VIS)
    _, raw = decompress_vbin(vbin_blob)
    latin = raw.decode("latin1")
    mapping: Dict[str, str] = {}
    # Match patterns like data/videos/B101_intro.mkv#v#00003# or #003#
    for m in re.finditer(r"([^\x00\"\'<>]{3,140}\.(?:mkv|webm|mp4))#([a-z])#(-?\d+)#(\d+)#", latin, re.IGNORECASE):
        vpath = m.group(1).replace("\\", "/")
        idx = int(m.group(4))
        mapping[f"video.vv{idx:03d}"] = Path(vpath).stem
    for m in re.finditer(r"([^\x00\"\'<>]{3,140}\.(?:mkv|webm|mp4))#([a-z])#(\d+)#", latin, re.IGNORECASE):
        vpath = m.group(1).replace("\\", "/")
        idx = int(m.group(3))
        key = f"video.vv{idx:03d}"
        if key not in mapping:
            mapping[key] = Path(vpath).stem
    return mapping


def parse_ass_dialogues(ass_path: Path) -> List[Dict[str, Any]]:
    """
    Parse all Dialogue lines from an ASS file.
    ASS Dialogue format:
      Dialogue: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
    """
    text = ass_path.read_text(encoding="utf-8-sig", errors="replace")
    rows: List[Dict[str, Any]] = []
    for line_no, raw_line in enumerate(text.splitlines()):
        if not raw_line.startswith("Dialogue:"):
            continue
        payload = raw_line[len("Dialogue:") :].lstrip()
        parts = payload.split(",", 9)
        if len(parts) < 10:
            continue
        dlg_text = parts[9]
        rows.append(
            {
                "line_no": line_no,
                "start": parts[1],
                "end": parts[2],
                "prefix": "Dialogue: " + ",".join(parts[:9]) + ",",
                "text": dlg_text,
            }
        )
    return rows


def process_one_video(vp: Path) -> Dict[str, Any] | None:
    # Fast header scan before spawning mkvmerge
    with open(vp, "rb") as f:
        head = f.read(65536)
    if b"S_TEXT" not in head:
        return None

    res = subprocess.run(
        [str(MKVMERGE), "-J", str(vp)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    info = json.loads(res.stdout)
    sub_tracks = [t for t in info.get("tracks", []) if t.get("type") == "subtitles"]
    if not sub_tracks:
        return None

    eng_track = next((t for t in sub_tracks if t.get("properties", {}).get("language") == "eng"), None)
    chi_track = next((t for t in sub_tracks if t.get("properties", {}).get("language") == "chi"), None)
    if not chi_track:
        return {
            "video": vp.name,
            "error": f"Missing chi track (langs={[t.get('properties',{}).get('language') for t in sub_tracks]})",
        }

    chi_ass = OUT_SUBS_DIR / f"{vp.name}_chi.ass"
    if eng_track:
        eng_ass = OUT_SUBS_DIR / f"{vp.name}_eng.ass"
        subprocess.run(
            [
                str(MKVEXTRACT),
                str(vp),
                "tracks",
                f"{eng_track['id']}:{eng_ass}",
                f"{chi_track['id']}:{chi_ass}",
            ],
            capture_output=True,
            check=True,
        )
        base_ass = eng_ass
        base_dlgs = parse_ass_dialogues(eng_ass)
        no_eng = False
    else:
        subprocess.run(
            [str(MKVEXTRACT), str(vp), "tracks", f"{chi_track['id']}:{chi_ass}"],
            capture_output=True,
            check=True,
        )
        base_ass = chi_ass
        base_dlgs = parse_ass_dialogues(chi_ass)
        no_eng = True

    chi_dlgs = parse_ass_dialogues(chi_ass)

    return {
        "video": vp.name,
        "size_bytes": vp.stat().st_size,
        "eng_track_id": eng_track["id"] if eng_track else None,
        "chi_track_id": chi_track["id"],
        "eng_ass": str(base_ass),
        "chi_ass": str(chi_ass),
        "eng_dialogues": base_dlgs,
        "chi_line_count": len(chi_dlgs),
        "no_eng": no_eng,
    }


def main() -> None:
    assert MKVMERGE.exists() and MKVEXTRACT.exists(), "MKVToolNix not found!"
    OUT_SUBS_DIR.mkdir(parents=True, exist_ok=True)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/3] VBIN에서 컷신 영상 이름 매핑 확인 중...")
    vid_names = map_video_names_from_vbin()
    print(f"      매핑된 영상 이름: {len(vid_names)}개")

    all_vids = sorted(GAME_VID_DIR.glob("video.vv*"))
    print(f"[2/3] 전체 {len(all_vids)}개 영상 중 자막 트랙 추출 중...")

    extracted: List[Dict[str, Any]] = []
    errors: List[str] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(process_one_video, vp): vp for vp in all_vids}
        for fut in as_completed(futs):
            res = fut.result()
            if res is None:
                continue
            if "error" in res:
                errors.append(f"{res['video']}: {res['error']}")
            else:
                extracted.append(res)

    if errors:
        print("경고(트랙 누락):", errors)

    # Sort videos by readable name (Book progression) then filename
    def sort_key(item: Dict[str, Any]) -> Tuple[str, str]:
        nm = vid_names.get(item["video"], "")
        return (nm.lower() if nm else "zzz", item["video"])

    extracted.sort(key=sort_key)

    # Build translation items (keep every video's dialogue in exact playback order)
    # Use eng_ass as the base ASS template so timing & line count always match English 1:1!
    print("[3/3] 컷신 자막 청크 및 videos_map.json 생성 중...")
    all_items: List[Dict[str, str]] = []
    videos_map: Dict[str, Any] = {"videos": {}, "keys": {}}
    key_seq = 0
    total_words = 0

    for vinfo in extracted:
        vfile = vinfo["video"]
        vlabel = vid_names.get(vfile, vfile)
        scene_label = f"{vfile} ({vlabel})" if vlabel != vfile else vfile

        video_key_list: List[str] = []
        for d_idx, dlg in enumerate(vinfo["eng_dialogues"]):
            txt = dlg["text"].strip()
            if not txt:
                continue
            key_seq += 1
            key = f"VID_{key_seq:04d}"
            # Convert ASS \N to <br/> in en so translators see the exact same line-break tag as main chunks!
            en_clean = txt.replace(r"\N", "<br/>").replace(r"\n", "<br/>")
            total_words += len(en_clean.replace("<br/>", " ").split())
            all_items.append(
                {
                    "key": key,
                    "speaker": f"Cutscene ({dlg['start'][:-3]}~{dlg['end'][:-3]})",
                    "scene": scene_label,
                    "en": en_clean,
                    "ko": "",
                }
            )
            video_key_list.append(key)
            videos_map["keys"][key] = {
                "video": vfile,
                "scene": scene_label,
                "ass_line_no": dlg["line_no"],
                "start": dlg["start"],
                "end": dlg["end"],
                "en": en_clean,
                "raw_ass_text": dlg["text"],
            }

        videos_map["videos"][vfile] = {
            "label": vlabel,
            "size_bytes": vinfo["size_bytes"],
            "eng_track_id": vinfo["eng_track_id"],
            "chi_track_id": vinfo["chi_track_id"],
            "eng_ass": vinfo["eng_ass"],
            "chi_ass": vinfo["chi_ass"],
            "key_count": len(video_key_list),
            "keys": video_key_list,
        }

    # Remove previous chunk_vid_*.json if re-running
    for old in CHUNKS_DIR.glob("chunk_vid_*.json"):
        old.unlink()

    # Split into ~250-line chunks keeping each video intact inside one chunk!
    chunks: List[List[Dict[str, str]]] = []
    cur_chunk: List[Dict[str, str]] = []
    for vinfo in extracted:
        vfile = vinfo["video"]
        vkeys = set(videos_map["videos"][vfile]["keys"])
        vitems = [it for it in all_items if it["key"] in vkeys]
        if not vitems:
            continue
        if cur_chunk and len(cur_chunk) + len(vitems) > 270:
            chunks.append(cur_chunk)
            cur_chunk = []
        cur_chunk.extend(vitems)
    if cur_chunk:
        chunks.append(cur_chunk)

    chunk_files: List[str] = []
    for c_idx, ch in enumerate(chunks, start=1):
        cf = CHUNKS_DIR / f"chunk_vid_{c_idx:02d}.json"
        with open(cf, "w", encoding="utf-8") as f:
            json.dump(ch, f, ensure_ascii=False, indent=2)
        chunk_files.append(f"{cf.name} ({len(ch)}줄)")

    with open(OUT_MAP, "w", encoding="utf-8") as f:
        json.dump(videos_map, f, ensure_ascii=False, indent=2)

    print("\n=== 컷신 영상 자막 추출 완료 ===")
    print(f"  자막 있는 영상 수 : {len(extracted)}개")
    print(f"  총 자막 줄 수     : {len(all_items):,}줄 (약 {total_words:,} 영단어)")
    print(f"  생성된 청크 파일  : {len(chunks)}개 -> {', '.join(chunk_files)}")
    print(f"  매핑 파일         : {OUT_MAP}")


if __name__ == "__main__":
    main()
