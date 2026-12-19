"""
Deduplicate English texts, infer Scene & Speaker metadata, split into ~250-line
scene-grouped chunks in game progression order (UI/Menu + Book 0~6 + Common),
and generate:
  - chunks/chunk_001.json ... chunk_NNN.json
  - extracted/dedup_map.json
  - progress.csv
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent

FULL_JSON = REPO / "data" / "vbin_texts_full.json"
CHUNKS_DIR = REPO / "work" / "chunks"
DEDUP_MAP_PATH = REPO / "data" / "dedup_map.json"
PROGRESS_CSV = REPO / "work" / "progress.csv"

TARGET_CHUNK_SIZE = 250
MAX_MERGE_SIZE = 270
SPLIT_THRESHOLD = 285

PURE_TAG_RE = re.compile(r"^\s*(?:<[^>]+>|\{[^}]+\})+\s*$")
PURE_DEBUG_CODE_RE = re.compile(r"^\s*(?:B?\d{3,4})\s*$")
CHAR_SPEAKER_RE = re.compile(r"Display text by character '([^']+)'")
BOOK_CHAP_RE = re.compile(r"(?<![A-Za-z0-9])(B([0-6])\d\d)(?![0-9])", re.IGNORECASE)
ROOM_NUM_RE = re.compile(r"(?<![A-Za-z0-9])([0-6])\d{3}_([A-Za-z0-9_]+)")
NAME_PREFIX_RE = re.compile(r"^Id:\s*\d+\s*-\s*([^:]+):")

UI_PREFIX_KEYWORDS = (
    "main_menu",
    "sys_main_menu",
    "sys_loca",
    "sys_options",
    "show_save_request",
    "msg_",
    "0010_travel_map",
    "0010_hide_map",
    "0010_show_map",
    "inventory",
    "achievement",
    "credits",
    "tutorial",
    "loading",
    "savegame",
)


def natural_sort_key(s: str) -> List[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def clean_speaker(raw_speaker: str) -> str:
    """Normalize Visionaire internal character names into translator-friendly speaker names."""
    s = raw_speaker.strip()
    if not s:
        return ""
    low = s.lower()
    if "npc_dummy" in low or low == "dummy":
        return "NPC"
    # Strip leading 4-digit scene prefix like 6060_King_Stephen or 0021_William_young
    s = re.sub(r"^\d{4}_", "", s)
    # Strip common costume/book/age suffixes for cleaner grouping
    s = re.sub(
        r"_(?:B[0-6](?:\d\d)?|EP\d|young_poor|youngster|young|old|poor|rich|disguised|head|shiringmap|map|injured|wounded|bloody|winter|summer|night|hooded|coat|cloak|monk|priest|novice|bishop|prior_alt|alt\d*)$",
        "",
        s,
        flags=re.IGNORECASE,
    )
    # Repeat once in case of double suffix like Aliena_young_poor
    s = re.sub(
        r"_(?:B[0-6](?:\d\d)?|young|old|poor|disguised|head|map|winter|hooded|monk|novice)$",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = s.replace("_", " ").strip()
    return s


def infer_speaker(rec_name: str, speech: str, is_ui: bool) -> str:
    m = CHAR_SPEAKER_RE.search(rec_name)
    if m:
        return clean_speaker(m.group(1))
    if "Display narration" in rec_name:
        return "Narrator"
    if is_ui:
        return "UI"
    # Dialog choice pattern e.g. B202_D4: B202_D4_m01_t02_ALIENA or B605_D6: ...
    m_choice = re.search(r"_m\d+_t\d+_([A-Z][A-Za-z]+)", rec_name)
    if m_choice:
        return f"Choice ({m_choice.group(1).title()})"
    if re.search(r"B[0-6]\d\d_D\d+", rec_name, re.IGNORECASE):
        return "Choice"
    if "sys_tpote_think_" in rec_name:
        return "Thought"
    if "sys_tpote_decisions_" in rec_name:
        return "Decision"
    if "_clue_" in rec_name:
        return "Clue/Note"
    if re.search(r"_i\d{3}_", rec_name):
        return "Item"
    if "0000_header_" in rec_name:
        return "Location"
    if ": obj_" in rec_name:
        return "Object"
    # Try speech filename hints like charAgnes, charAlfred, D01Agnes
    if speech:
        fn = speech.replace("/", "\\").split("\\")[-1]
        m_ch = re.search(r"char([A-Z][a-z]+)", fn)
        if m_ch:
            return m_ch.group(1)
    return ""


def classify_record(rec_name: str, speech: str) -> Tuple[int, str, str, str]:
    """
    Classify record into (section_order, section_label, scene_id, natural_order_hint).
    section_order:
      0 = UI / Menu / Maps / System
      1 = Book 0 (Prologue)
      2 = Book 1
      3 = Book 2
      4 = Book 3
      5 = Book 4
      6 = Book 5
      7 = Book 6
      8 = Common / Standard / Other
    """
    low_name = rec_name.lower()
    sp_norm = speech.replace("/", "\\")

    # 1. Check UI / Menu / Map / System first (when no story speech)
    m_pref = NAME_PREFIX_RE.match(rec_name)
    pref = m_pref.group(1).strip() if m_pref else ""
    low_pref = pref.lower()

    if not sp_norm:
        if any(kw in low_pref or kw in low_name for kw in UI_PREFIX_KEYWORDS):
            if "main_menu" in low_pref or "main_menu" in low_name:
                return (0, "UI/메뉴", "UI_MainMenu", rec_name)
            if "map" in low_pref:
                return (0, "UI/메뉴", "UI_Maps", rec_name)
            if "sys_loca" in low_pref:
                return (0, "UI/메뉴", "UI_SystemLoca", rec_name)
            return (0, "UI/메뉴", "UI_General", rec_name)

    # 2. Extract Book & Scene from speech path (most accurate!)
    if sp_norm:
        parts = sp_norm.split("\\")
        # Typical: data\speech\EN\B101\B101_1040_Woods_Grave\file.opus#...
        if len(parts) >= 4:
            folder = parts[3].upper()
            m_b = re.match(r"^B([0-6])\d\d$", folder)
            if m_b:
                book_num = int(m_b.group(1))
                scene = parts[4] if len(parts) >= 5 else folder
                fn = parts[-1].split("#")[0]
                return (book_num + 1, f"Book {book_num}", scene, f"{folder}/{scene}/{fn}")
            if "STANDARD" in folder:
                scene = parts[4] if len(parts) >= 5 else folder
                fn = parts[-1].split("#")[0]
                return (8, "공용/기타", f"Common_{scene}", f"{folder}/{scene}/{fn}")

    # 3. Extract Book & Scene from rec_name (e.g. B202_D4, sys_tpote: B202_i002, sys_tpote_think_B301)
    m_bn = BOOK_CHAP_RE.search(rec_name)
    if m_bn:
        chap = m_bn.group(1).upper()
        book_num = int(m_bn.group(2))
        if "sys_tpote_think_" in low_name:
            scene = f"{chap}_Thoughts"
        elif "sys_tpote_decisions_" in low_name:
            scene = f"{chap}_Decisions"
        elif low_pref == "sys_tpote":
            if "_clue_" in low_name:
                scene = f"{chap}_Clues"
            elif re.search(r"_i\d{3}_", low_name):
                scene = f"{chap}_Items"
            else:
                scene = f"{chap}_System"
        else:
            scene = pref if pref else chap
        return (book_num + 1, f"Book {book_num}", scene, f"{chap}/{scene}/{rec_name}")

    # 3b. Travel header e.g. 0000_header_Travel_6_n02 -> Book 6
    m_tr = re.search(r"0000_header_Travel_([0-6])", rec_name, re.IGNORECASE)
    if m_tr:
        bnum = int(m_tr.group(1))
        return (bnum + 1, f"Book {bnum}", f"B{bnum}00_TravelHeaders", rec_name)

    # 3c. Shared BXXX_ items/documents
    if "bxxx_" in low_name:
        return (0, "UI/메뉴", "UI_SharedItems_Docs", rec_name)

    # 4. Extract Book from 4-digit room code (e.g. 4010_winchester_main -> Book 4)
    m_rm = ROOM_NUM_RE.search(pref or rec_name)
    if m_rm:
        d = int(m_rm.group(1))
        scene = m_rm.group(0)
        if 1 <= d <= 6:
            return (d + 1, f"Book {d}", scene, f"B{d}00/{scene}/{rec_name}")
        else:
            # 0xxx scenes (e.g. 0090_shiring_main)
            return (0, "UI/메뉴", f"UI_Map_{scene}", rec_name)

    # 5. Remaining system/common entries
    if "sys_tpote" in low_pref:
        return (8, "공용/기타", "Common_System", rec_name)
    return (8, "공용/기타", f"Other_{pref}" if pref else "Other_Misc", rec_name)


def build_chunks() -> None:
    with open(FULL_JSON, "r", encoding="utf-8") as f:
        recs = json.load(f)["records"]

    # Step 1: Collect all translatable records (lang_id=9 non-empty AND en non-empty, excluding pure tags/debug room codes)
    # Also include real EN-only save-dialog prompts (Overwrite?, Delete?, Load?) if present in show_save_request
    dedup_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    skipped_pure_tags = 0
    skipped_debug_codes = 0
    total_translatable_instances = 0

    for r in recs:
        by_l = {l["lang_id"]: l for l in r["langs"]}
        en_l = by_l.get(1)
        zh_l = by_l.get(9)
        en = en_l["text"] if en_l else ""
        sp = en_l["speech"] if en_l else ""
        zh = zh_l["text"] if zh_l else ""

        if not en.strip():
            continue
        # Only include records that have ZH-SC (actual in-game localized strings),
        # plus save confirmation prompts in show_save_request
        is_save_prompt = "show_save_request" in r["name"] and en.strip() in {
            "Overwrite?",
            "Delete?",
            "Load?",
        }
        if not zh.strip() and not is_save_prompt:
            continue

        if PURE_TAG_RE.match(en):
            skipped_pure_tags += 1
            continue
        # Skip internal debug room number buttons in sys_main_menu like "1001", "B301"
        if "obj_button_ch" in r["name"] or "obj_button_room_" in r["name"]:
            if PURE_DEBUG_CODE_RE.match(en):
                skipped_debug_codes += 1
                continue

        sec_ord, sec_label, scene, sort_hint = classify_record(r["name"], sp)
        speaker = infer_speaker(r["name"], sp, is_ui=(sec_ord == 0))
        dedup_groups[en].append(
            {
                "index": r["index"],
                "id": r["id"],
                "sec_ord": sec_ord,
                "sec_label": sec_label,
                "scene": scene,
                "speaker": speaker,
                "sort_hint": sort_hint,
                "has_speech": bool(sp),
            }
        )
        total_translatable_instances += 1

    # Step 2: Pick primary placement (earliest Book/Scene, preferring voiced/UI over misc) for each unique English string
    unique_items: List[Dict[str, Any]] = []
    for en_text, occs in dedup_groups.items():
        # Sort occurrences so primary scene is the earliest progression order
        occs_sorted = sorted(
            occs,
            key=lambda x: (x["sec_ord"], not x["has_speech"], natural_sort_key(x["sort_hint"]), x["index"]),
        )
        primary = occs_sorted[0]
        # Prefer first non-empty speaker among occurrences in the same section
        speaker = primary["speaker"]
        if not speaker:
            for o in occs_sorted:
                if o["speaker"]:
                    speaker = o["speaker"]
                    break
        unique_items.append(
            {
                "en": en_text,
                "indices": [o["index"] for o in occs_sorted],
                "sec_ord": primary["sec_ord"],
                "sec_label": primary["sec_label"],
                "scene": primary["scene"],
                "speaker": speaker,
                "sort_hint": primary["sort_hint"],
                "count": len(occs_sorted),
            }
        )

    # Sort all unique items by progression order -> scene -> natural dialogue order
    unique_items.sort(
        key=lambda x: (
            x["sec_ord"],
            natural_sort_key(x["scene"]),
            natural_sort_key(x["sort_hint"]),
            x["indices"][0],
        )
    )

    # Assign stable keys K00001..KXXXXX
    for i, item in enumerate(unique_items, start=1):
        item["key"] = f"K{i:05d}"

    # Step 3: Group by (sec_ord, sec_label, scene) and form ~250-line chunks keeping scenes together
    scene_buckets: List[Tuple[int, str, str, List[Dict[str, Any]]]] = []
    for item in unique_items:
        if (
            scene_buckets
            and scene_buckets[-1][0] == item["sec_ord"]
            and scene_buckets[-1][2] == item["scene"]
        ):
            scene_buckets[-1][3].append(item)
        else:
            scene_buckets.append((item["sec_ord"], item["sec_label"], item["scene"], [item]))

    chunks: List[Dict[str, Any]] = []
    cur_sec_ord = -1
    cur_sec_label = ""
    cur_scenes: List[str] = []
    cur_items: List[Dict[str, Any]] = []

    def flush_current() -> None:
        nonlocal cur_scenes, cur_items
        if not cur_items:
            return
        chunks.append(
            {
                "sec_ord": cur_sec_ord,
                "sec_label": cur_sec_label,
                "scenes": list(cur_scenes),
                "items": list(cur_items),
            }
        )
        cur_scenes = []
        cur_items = []

    for sec_ord, sec_label, scene, items in scene_buckets:
        # Never mix different top-level sections (UI vs Book 0 vs Book 1 ... vs Common)
        if sec_ord != cur_sec_ord:
            flush_current()
            cur_sec_ord = sec_ord
            cur_sec_label = sec_label

        # If this single scene is huge (> SPLIT_THRESHOLD), flush current and split it cleanly
        if len(items) > SPLIT_THRESHOLD:
            flush_current()
            # Split into near-equal parts around TARGET_CHUNK_SIZE
            n_parts = max(2, round(len(items) / TARGET_CHUNK_SIZE))
            part_size = (len(items) + n_parts - 1) // n_parts
            for p_idx in range(n_parts):
                sub = items[p_idx * part_size : (p_idx + 1) * part_size]
                if not sub:
                    continue
                chunks.append(
                    {
                        "sec_ord": sec_ord,
                        "sec_label": sec_label,
                        "scenes": [f"{scene} ({p_idx + 1}/{n_parts})"],
                        "items": sub,
                    }
                )
            continue

        # If adding this scene exceeds MAX_MERGE_SIZE and we already have a decent chunk, flush first
        if cur_items and len(cur_items) + len(items) > MAX_MERGE_SIZE:
            flush_current()

        cur_scenes.append(scene)
        cur_items.extend(items)

    flush_current()

    # Step 4: Write chunks\chunk_001.json ..., dedup_map.json, progress.csv
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    # Remove old chunk files if re-running
    for old in CHUNKS_DIR.glob("chunk_*.json"):
        old.unlink()

    dedup_map: Dict[str, Any] = {}
    progress_rows: List[Dict[str, Any]] = []
    speaker_filled = 0
    scene_filled = 0

    for c_idx, ch in enumerate(chunks, start=1):
        chunk_name = f"chunk_{c_idx:03d}"
        chunk_file = CHUNKS_DIR / f"{chunk_name}.json"

        out_lines = []
        word_count = 0
        for item in ch["items"]:
            if item["speaker"]:
                speaker_filled += 1
            if item["scene"]:
                scene_filled += 1
            word_count += len(item["en"].split())
            out_lines.append(
                {
                    "key": item["key"],
                    "speaker": item["speaker"],
                    "scene": item["scene"],
                    "en": item["en"],
                    "ko": "",
                }
            )
            dedup_map[item["key"]] = {
                "chunk": chunk_name,
                "en": item["en"],
                "indices": item["indices"],
                "scene": item["scene"],
                "speaker": item["speaker"],
            }

        with open(chunk_file, "w", encoding="utf-8") as f:
            json.dump(out_lines, f, ensure_ascii=False, indent=2)

        # Build concise Korean-friendly scene summary
        sc_list = ch["scenes"]
        if len(sc_list) == 1:
            sc_summary = f"[{ch['sec_label']}] {sc_list[0]}"
        elif len(sc_list) <= 3:
            sc_summary = f"[{ch['sec_label']}] " + ", ".join(sc_list)
        else:
            sc_summary = f"[{ch['sec_label']}] {sc_list[0]} ~ {sc_list[-1]} (총 {len(sc_list)}개 씬)"

        progress_rows.append(
            {
                "청크번호": chunk_name,
                "장면": sc_summary,
                "줄수": len(out_lines),
                "단어수": word_count,
                "담당자": "",
                "상태": "미시작",
            }
        )

    with open(DEDUP_MAP_PATH, "w", encoding="utf-8") as f:
        json.dump(dedup_map, f, ensure_ascii=False, separators=(",", ":"))

    with open(PROGRESS_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["청크번호", "장면", "줄수", "단어수", "담당자", "상태"]
        )
        writer.writeheader()
        writer.writerows(progress_rows)

    sec_summary = Counter()
    sec_lines = Counter()
    for ch in chunks:
        sec_summary[ch["sec_label"]] += 1
        sec_lines[ch["sec_label"]] += len(ch["items"])

    print("=== 청크 생성 완료 ===")
    print(f"원본 번역 대상 항목(중복 포함): {total_translatable_instances:,}줄")
    print(f"중복 제거 후 고유 번역 줄 수  : {len(unique_items):,}줄 (중복 절감: {total_translatable_instances - len(unique_items):,}줄)")
    print(f"제외된 순수 태그/디버그 코드  : 태그 {skipped_pure_tags}개, 디버그코드 {skipped_debug_codes}개")
    print(f"화자 정보 부착률              : {speaker_filled:,} / {len(unique_items):,} ({speaker_filled*100/len(unique_items):.1f}%)")
    print(f"씬 정보 부착률                : {scene_filled:,} / {len(unique_items):,} ({scene_filled*100/len(unique_items):.1f}%)")
    print(f"생성된 총 청크 파일 수        : {len(chunks)}개")
    print("섹션별 분포:")
    for lbl in ["UI/메뉴", "Book 0", "Book 1", "Book 2", "Book 3", "Book 4", "Book 5", "Book 6", "공용/기타"]:
        if sec_summary[lbl]:
            print(f"  {lbl:<8}: {sec_summary[lbl]:2d}개 청크 ({sec_lines[lbl]:5,}줄)")


if __name__ == "__main__":
    build_chunks()
