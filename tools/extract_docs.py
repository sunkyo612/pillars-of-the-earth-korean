"""
Extract in-game Documents (45 documents from DocumentCache_EN_1~3.lua),
16 hidden Texts lines (Book 2 Ch 5 where EN had placeholder keys), and
the game Window Title (MLWindowTitle.lua) into a single translation chunk:
  - chunks/chunk_docs.json
  - extracted/docs_map.json
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from vis_vbin import (
    decompress_vbin,
    extract_vbin_from_vis,
    parse_scripts_table,
    parse_texts_table,
)

REPO = Path(__file__).resolve().parent.parent

BACKUP_VIS = REPO / "backup" / "data.vis"
OUT_CHUNK = REPO / "work" / "chunks" / "chunk_docs.json"
OUT_MAP = REPO / "data" / "docs_map.json"

DOC_BLOCK_RE = re.compile(
    r'(?:local\s+)?document = \{\}\s*'
    r'document\.lineCount = (-?\d+)\s*'
    r'document\.textLines =\s*\{(.*?)\}\s*'
    r'documents\["[^"]+"\]\["([^"]+)"\] = document',
    re.DOTALL,
)
DOC_LINE_RE = re.compile(r'\[(\d+)\]\s*=\s*"((?:\\.|[^"\\])*)"')

HIDDEN_TEXT_INDICES = [
    12660, 12661, 12662, 12664,
    12672, 12673, 12674, 12675, 12676, 12677,
    12678, 12679, 12680, 12685, 12686, 12687,
]


def lua_unescape(s: str) -> str:
    return (
        s.replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\\\", "\\")
    )


def reconstruct_document_text(raw_lines: List[str]) -> str:
    """
    Join soft-wrapped lines inside paragraphs while preserving intentional
    paragraph breaks (empty lines -> '<br/><br/>') and short header/signature lines ('<br/>').
    """
    # Strip trailing padding-only lines (spaces/empty)
    lines = list(raw_lines)
    while lines and not lines[-1].strip():
        lines.pop()

    paragraphs: List[str] = []
    cur_group: List[str] = []

    def flush_group() -> None:
        if not cur_group:
            return
        # Join lines that were soft-wrapped (previous line ends with space or is long >= 34 chars
        # and does not look like a standalone salutation/signature)
        merged: List[str] = []
        for idx, raw_l in enumerate(cur_group):
            txt = raw_l.strip()
            if not merged:
                merged.append(txt)
                continue
            prev_raw = cur_group[idx - 1]
            # In Visionaire's DocumentCache_EN, soft-wrapped lines almost always end with a trailing space
            # or exceed ~32 chars without ending a standalone header/salutation
            is_soft_wrap = prev_raw.endswith(" ") or (
                len(prev_raw.strip()) >= 34
                and not prev_raw.strip().endswith(("–", "—", ":"))
            )
            if is_soft_wrap:
                merged[-1] = merged[-1] + " " + txt
            else:
                merged.append(txt)
        paragraphs.append("<br/>".join(merged))
        cur_group.clear()

    for l in lines:
        if not l.strip():
            flush_group()
            paragraphs.append("")  # marks blank line separator
        else:
            cur_group.append(l)
    flush_group()

    # Collapse consecutive blank markers and join cleanly
    out_parts: List[str] = []
    for p in paragraphs:
        if p == "":
            if out_parts and out_parts[-1] != "":
                out_parts.append("")
        else:
            out_parts.append(p)
    # Build final string where "" produces <br/><br/>
    result_tokens: List[str] = []
    i = 0
    while i < len(out_parts):
        if out_parts[i] == "":
            i += 1
            continue
        if result_tokens:
            # Check if there was a blank line before this paragraph
            if i > 0 and out_parts[i - 1] == "":
                result_tokens.append("<br/><br/>")
            else:
                result_tokens.append("<br/>")
        result_tokens.append(out_parts[i])
        i += 1
    return "".join(result_tokens)


def extract_docs() -> None:
    vbin_blob, _ = extract_vbin_from_vis(BACKUP_VIS)
    _, raw = decompress_vbin(vbin_blob)
    _, _, scripts = parse_scripts_table(raw)
    _, _, texts = parse_texts_table(raw)

    by_name = {sc.name: sc for sc in scripts}

    chunk_items: List[Dict[str, str]] = []
    docs_map: Dict[str, Any] = {}

    # 1. Extract all 45 documents from DocumentCache_EN_1~3.lua
    doc_num = 0
    for part in (1, 2, 3):
        en_name = f"lua/systems/documentSystem/DocumentCache_EN_{part}.lua"
        zh_name = f"lua/systems/documentSystem/DocumentCache_ZH-HANS_{part}.lua"
        en_code = by_name[en_name].body.replace("<br/>", "\n")
        zh_code = by_name[zh_name].body.replace("<br/>", "\n")

        # Verify ZH-HANS has the same doc_ids in this part
        zh_ids = {m.group(3) for m in DOC_BLOCK_RE.finditer(zh_code)}

        for m in DOC_BLOCK_RE.finditer(en_code):
            doc_id = m.group(3)
            if doc_id not in zh_ids:
                raise ValueError(f"Document {doc_id} found in {en_name} but missing from {zh_name}")
            raw_lines = [lua_unescape(lm.group(2)) for lm in DOC_LINE_RE.finditer(m.group(2))]
            en_text = reconstruct_document_text(raw_lines)
            doc_num += 1
            key = f"DOC_{doc_num:03d}"
            chunk_items.append(
                {
                    "key": key,
                    "speaker": "Document",
                    "scene": doc_id,
                    "en": en_text,
                    "ko": "",
                }
            )
            docs_map[key] = {
                "type": "document",
                "part": part,
                "zh_script_name": zh_name,
                "doc_id": doc_id,
                "en": en_text,
            }

    # 2. Extract 16 hidden Texts lines (EN had placeholder keys, so provide ZH + FR reference)
    for h_i, rec_idx in enumerate(HIDDEN_TEXT_INDICES, start=1):
        rec = texts[rec_idx]
        by_l = {l.lang_id: l.text for l in rec.langs}
        zh_ref = by_l.get(9, "")
        fr_ref = by_l.get(2, "")
        is_thought = "think" in rec.name.lower()
        key = f"HID_{h_i:03d}"
        en_ref = f"[ZH] {zh_ref} / [FR] {fr_ref}"
        chunk_items.append(
            {
                "key": key,
                "speaker": "Thought (Jack)" if is_thought else "Jack",
                "scene": "B205_2023_Kingsbridge_Cathedral_Front",
                "en": en_ref,
                "ko": "",
            }
        )
        docs_map[key] = {
            "type": "hidden_text",
            "index": rec_idx,
            "rec_id": rec.rec_id,
            "en": en_ref,
            "zh": zh_ref,
            "fr": fr_ref,
        }

    # 3. Extract Window Title from MLWindowTitle.lua
    wt_key = "WTITLE_001"
    wt_en = "Ken Follett's The Pillars of the Earth"
    chunk_items.append(
        {
            "key": wt_key,
            "speaker": "UI",
            "scene": "WindowTitle",
            "en": wt_en,
            "ko": "",
        }
    )
    docs_map[wt_key] = {
        "type": "window_title",
        "script_name": "lua/globals/MLWindowTitle.lua",
        "en": wt_en,
    }

    OUT_CHUNK.parent.mkdir(parents=True, exist_ok=True)
    OUT_MAP.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_CHUNK, "w", encoding="utf-8") as f:
        json.dump(chunk_items, f, ensure_ascii=False, indent=2)
    with open(OUT_MAP, "w", encoding="utf-8") as f:
        json.dump(docs_map, f, ensure_ascii=False, indent=2)

    words = sum(len(x["en"].replace("<br/>", " ").split()) for x in chunk_items[:doc_num])
    print(f"=== 문서 및 누락 텍스트 추출 완료 ===")
    print(f"  문서(Document)      : {doc_num}개 (약 {words:,} 영단어)")
    print(f"  숨은 대사(Book 2)   : {len(HIDDEN_TEXT_INDICES)}줄")
    print(f"  게임 창 제목        : 1줄")
    print(f"  총 항목 수          : {len(chunk_items)}개")
    print(f"  번역용 청크 저장    : {OUT_CHUNK}")
    print(f"  매핑 파일 저장      : {OUT_MAP}")


if __name__ == "__main__":
    extract_docs()
