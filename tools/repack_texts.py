"""
Repack VBIN Texts back into a new data.vis file.

Supports two modes:
  1. --from-full <vbin_texts_full.json>
     Rebuilds the entire Texts table directly from a lossless full JSON dump.
  2. --translations <file.json|file.csv> [--lang-id 9]
     Reads original data.vis, applies non-empty 'ko' translations onto the target
     language slot (default lang_id=9, Simplified Chinese / ZH-HANS), and writes a new data.vis.

Never overwrites the input data.vis in-place.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Dict, List, Optional

from vis_vbin import (
    LangEntry,
    TextRecord,
    compress_vbin,
    decompress_vbin,
    extract_vbin_from_vis,
    parse_texts_table,
    rebuild_vbin_raw,
    repack_vis3_with_vbin,
)

REPO = Path(__file__).resolve().parent.parent
DEFAULT_VIS = REPO / "backup" / "data.vis"
DEFAULT_OUT = REPO / "out" / "data.vis"


def load_records_from_full_json(full_json_path: Path) -> List[TextRecord]:
    with open(full_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw_recs = data["records"] if isinstance(data, dict) else data
    records: List[TextRecord] = []
    for item in raw_recs:
        langs = [
            LangEntry(
                lang_id=int(le["lang_id"]),
                text=le["text"],
                speech=le["speech"],
            )
            for le in item["langs"]
        ]
        records.append(
            TextRecord(
                index=int(item["index"]),
                name=item["name"],
                rec_id=int(item["id"]),
                parent_id=int(item["parent_id"]),
                owner_table_id=int(item["owner_table_id"]),
                langs=langs,
            )
        )
    return records


def load_translation_map(tr_path: Path) -> Dict[int, str]:
    """Load {record_index: korean_text} (or {id: ...} fallback) from CSV or JSON."""
    by_index: Dict[int, str] = {}
    ext = tr_path.suffix.lower()
    if ext == ".csv":
        with open(tr_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                ko = (row.get("ko") or "").strip("\ufeff")
                if ko != "":
                    by_index[int(row["index"])] = ko
    elif ext == ".json":
        with open(tr_path, "r", encoding="utf-8") as f:
            items = json.load(f)
        for item in items:
            ko = item.get("ko") or ""
            if ko != "":
                by_index[int(item["index"])] = ko
    else:
        raise ValueError(f"Unsupported translation file format: {tr_path}")
    return by_index


def apply_translations(
    records: List[TextRecord],
    ko_by_index: Dict[int, str],
    target_lang_id: int = 9,
) -> int:
    """Apply Korean translations to target_lang_id slot. Returns count of modified records."""
    applied = 0
    for rec in records:
        if rec.index not in ko_by_index:
            continue
        ko_text = ko_by_index[rec.index]
        found = False
        for le in rec.langs:
            if le.lang_id == target_lang_id:
                le.text = ko_text
                found = True
                break
        if not found:
            rec.langs.append(LangEntry(lang_id=target_lang_id, text=ko_text, speech=""))
        applied += 1
    return applied


def repack(
    orig_vis: Path,
    out_vis: Path,
    from_full: Optional[Path] = None,
    translations: Optional[Path] = None,
    target_lang_id: int = 9,
) -> None:
    if not from_full and not translations:
        raise ValueError("Specify either --from-full or --translations")

    print(f"[1/4] 원본 data.vis 읽는 중: {orig_vis}")
    vbin_blob, _ = extract_vbin_from_vis(orig_vis)
    header_field, orig_raw = decompress_vbin(vbin_blob)
    start, end, orig_records = parse_texts_table(orig_raw)

    if from_full:
        print(f"[2/4] 전체 텍스트 JSON 로드 중: {from_full}")
        records = load_records_from_full_json(from_full)
        if len(records) != len(orig_records):
            raise ValueError(
                f"Record count mismatch: json={len(records)}, orig={len(orig_records)}"
            )
    else:
        assert translations is not None
        print(f"[2/4] 번역 파일 적용 중 (lang_id={target_lang_id}): {translations}")
        ko_map = load_translation_map(translations)
        records = orig_records
        applied = apply_translations(records, ko_map, target_lang_id=target_lang_id)
        print(f"      적용된 항목: {applied:,}줄")

    print("[3/4] VBIN 재조립 및 zlib 압축 중...")
    new_raw = rebuild_vbin_raw(orig_raw, start, end, records)
    new_vbin_blob = compress_vbin(header_field, new_raw)
    print(f"      새 VBIN: 원본 {len(new_raw):,} bytes -> 압축 {len(new_vbin_blob):,} bytes")

    print(f"[4/4] 새 data.vis 생성 중: {out_vis}")
    repack_vis3_with_vbin(orig_vis, new_vbin_blob, out_vis)
    print(f"완료! 생성된 파일: {out_vis} ({out_vis.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Repack VBIN Texts into a new data.vis")
    parser.add_argument("--vis", type=Path, default=DEFAULT_VIS, help="Path to original data.vis")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Path for rebuilt data.vis")
    parser.add_argument("--from-full", type=Path, default=None, help="Lossless vbin_texts_full.json")
    parser.add_argument("--translations", type=Path, default=None, help="Translated CSV or JSON")
    parser.add_argument("--lang-id", type=int, default=9, help="Target language ID (default: 9 = ZH-HANS)")
    args = parser.parse_args()
    repack(
        orig_vis=args.vis,
        out_vis=args.out,
        from_full=args.from_full,
        translations=args.translations,
        target_lang_id=args.lang_id,
    )


if __name__ == "__main__":
    main()
