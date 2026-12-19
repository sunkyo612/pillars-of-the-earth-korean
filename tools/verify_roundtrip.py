"""
End-to-end round-trip integrity test:
  backup\\data.vis -> extract -> vbin_texts_full.json -> repack -> temp data.vis
Verifies byte-for-byte SHA-256 identity at every single layer:
  1. Decompressed VBIN (132 MB)
  2. Compressed VBIN (#3062, 19.2 MB)
  3. Complete data.vis archive (158.7 MB)
"""

from __future__ import annotations

import sys
from pathlib import Path

from extract_texts import extract_all
from repack_texts import repack
from vis_vbin import (
    decompress_vbin,
    extract_vbin_from_vis,
    sha256_bytes,
    sha256_file,
)

REPO = Path(__file__).resolve().parent.parent

BACKUP_VIS = REPO / "backup" / "data.vis"
EXTRACTED_DIR = REPO / "data"
TEMP_VIS = REPO / "out" / "_roundtrip_test_data.vis"


def main() -> int:
    print("=== [1단계] 추출 실행 ===")
    extract_all(BACKUP_VIS, EXTRACTED_DIR)
    full_json = EXTRACTED_DIR / "vbin_texts_full.json"

    print("\n=== [2단계] 아무것도 수정하지 않고 재삽입 실행 ===")
    repack(orig_vis=BACKUP_VIS, out_vis=TEMP_VIS, from_full=full_json)

    print("\n=== [3단계] SHA-256 해시 정밀 비교 ===")
    orig_vbin, _ = extract_vbin_from_vis(BACKUP_VIS)
    new_vbin, _ = extract_vbin_from_vis(TEMP_VIS)

    _, orig_raw = decompress_vbin(orig_vbin)
    _, new_raw = decompress_vbin(new_vbin)

    h_raw_orig = sha256_bytes(orig_raw)
    h_raw_new = sha256_bytes(new_raw)
    h_vbin_orig = sha256_bytes(orig_vbin)
    h_vbin_new = sha256_bytes(new_vbin)
    h_vis_orig = sha256_file(BACKUP_VIS)
    h_vis_new = sha256_file(TEMP_VIS)

    print(f"1) VBIN 압축 해제본 ({len(orig_raw):,} bytes)")
    print(f"   원본: {h_raw_orig}")
    print(f"   재조립: {h_raw_new}")
    print(f"   일치 여부: {h_raw_orig == h_raw_new}")

    print(f"2) VBIN 압축본 #3062 ({len(orig_vbin):,} bytes)")
    print(f"   원본: {h_vbin_orig}")
    print(f"   재조립: {h_vbin_new}")
    print(f"   일치 여부: {h_vbin_orig == h_vbin_new}")

    print(f"3) data.vis 전체 파일 ({BACKUP_VIS.stat().st_size:,} bytes)")
    print(f"   원본: {h_vis_orig}")
    print(f"   재조립: {h_vis_new}")
    print(f"   일치 여부: {h_vis_orig == h_vis_new}")

    ok = (
        h_raw_orig == h_raw_new
        and h_vbin_orig == h_vbin_new
        and h_vis_orig == h_vis_new
    )

    # Clean up temporary round-trip file
    if TEMP_VIS.exists():
        TEMP_VIS.unlink()

    print("\n=== 최종 결과 ===")
    if ok:
        print("SUCCESS: 3단계 모두 100% 비트 단위 완전 일치!")
        return 0
    else:
        print("FAIL: 해시 불일치 발생!")
        return 1


if __name__ == "__main__":
    sys.exit(main())
