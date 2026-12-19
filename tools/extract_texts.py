"""
Extract VBIN Texts table from The Pillars of the Earth data.vis.

Outputs into extracted (by default):
  1. vbin_texts_full.json      : Lossless dump of all 56,641 Texts records (for exact round-trip).
  2. texts_for_translation.csv : UTF-8 BOM CSV for Excel/editing (en, zh_sc, ko).
  3. texts_for_translation.json: JSON list for automated translation pipelines.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Dict, List

from vis_vbin import (
    LANG_NAMES,
    TextRecord,
    decompress_vbin,
    extract_vbin_from_vis,
    parse_texts_table,
)

REPO = Path(__file__).resolve().parent.parent

DEFAULT_VIS = REPO / "backup" / "data.vis"
DEFAULT_OUT = REPO / "data"


def records_to_full_json(records: List[TextRecord]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for rec in records:
        result.append(
            {
                "index": rec.index,
                "id": rec.rec_id,
                "parent_id": rec.parent_id,
                "owner_table_id": rec.owner_table_id,
                "name": rec.name,
                "langs": [
                    {
                        "lang_id": le.lang_id,
                        "text": le.text,
                        "speech": le.speech,
                    }
                    for le in rec.langs
                ],
            }
        )
    return result


def extract_all(vis_path: Path, out_dir: Path) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/4] data.vis에서 VBIN 추출 중: {vis_path}")
    vbin_blob, vbin_entry = extract_vbin_from_vis(vis_path)
    print(f"      엔트리 #{vbin_entry.index}, 크기 {len(vbin_blob):,} bytes")

    print("[2/4] VBIN 압축 해제 및 Texts 테이블 파싱 중...")
    header_field, raw = decompress_vbin(vbin_blob)
    start, end, records = parse_texts_table(raw)
    print(f"      원본 VBIN {len(raw):,} bytes | Texts 테이블 0x{start:X}~0x{end:X} ({len(records):,}개 레코드)")

    full_path = out_dir / "vbin_texts_full.json"
    print(f"[3/4] 무손실 전체 데이터 저장 중: {full_path}")
    full_payload = {
        "meta": {
            "vbin_entry_index": vbin_entry.index,
            "vbin_header_field": header_field,
            "texts_start": start,
            "texts_end": end,
            "record_count": len(records),
            "lang_names": {str(k): v for k, v in LANG_NAMES.items()},
        },
        "records": records_to_full_json(records),
    }
    with open(full_path, "w", encoding="utf-8") as f:
        json.dump(full_payload, f, ensure_ascii=False, indent=None, separators=(",", ":"))

    # Build translation-friendly exports (rows that have EN or ZH-SC text)
    csv_path = out_dir / "texts_for_translation.csv"
    tr_json_path = out_dir / "texts_for_translation.json"
    print(f"[4/4] 번역 작업용 CSV/JSON 저장 중: {out_dir}")

    tr_rows: List[Dict[str, Any]] = []
    en_unique = set()
    zh_unique = set()
    en_count = 0
    zh_count = 0
    both_count = 0

    for rec in records:
        by_lang = {le.lang_id: le for le in rec.langs}
        en = by_lang[1].text if 1 in by_lang else ""
        en_sp = by_lang[1].speech if 1 in by_lang else ""
        zh = by_lang[9].text if 9 in by_lang else ""
        has_en = bool(en.strip())
        has_zh = bool(zh.strip())
        if not has_en and not has_zh:
            continue
        if has_en:
            en_count += 1
            en_unique.add(en)
        if has_zh:
            zh_count += 1
            zh_unique.add(zh)
        if has_en and has_zh:
            both_count += 1
        tr_rows.append(
            {
                "index": rec.index,
                "id": rec.rec_id,
                "has_speech": bool(en_sp),
                "context": rec.name,
                "en": en,
                "zh_sc": zh,
                "ko": "",
            }
        )

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["index", "id", "has_speech", "context", "en", "zh_sc", "ko"],
        )
        writer.writeheader()
        for row in tr_rows:
            writer.writerow(row)

    with open(tr_json_path, "w", encoding="utf-8") as f:
        json.dump(tr_rows, f, ensure_ascii=False, indent=2)

    stats = {
        "total_records": len(records),
        "exported_rows": len(tr_rows),
        "en_non_empty": en_count,
        "en_unique": len(en_unique),
        "zh_sc_non_empty": zh_count,
        "zh_sc_unique": len(zh_unique),
        "both_en_and_zh_sc": both_count,
        "full_json": str(full_path),
        "csv": str(csv_path),
        "tr_json": str(tr_json_path),
    }
    print(
        f"완료! 전체 레코드 {stats['total_records']:,}개 중 번역 대상 {stats['exported_rows']:,}줄 추출 "
        f"(영어 {en_count:,}줄 / 고유 {len(en_unique):,}줄, 중국어간체 {zh_count:,}줄)"
    )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract VBIN Texts from data.vis")
    parser.add_argument("--vis", type=Path, default=DEFAULT_VIS, help="Path to original data.vis")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output directory")
    args = parser.parse_args()
    extract_all(args.vis, args.out)


if __name__ == "__main__":
    main()
