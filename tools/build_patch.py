"""
Assemble translated chunk JSON files (translations/) into a patched data.vis.
Korean goes into the Simplified Chinese slot (lang_id 9), whose font (ZH-HANS.otf) has Hangul;
the language menu label "简体中文" becomes "한국어". All other languages stay unchanged.

Supports:
  - Main game Texts chunks (chunk_001.json ~ chunk_091.json via dedup_map.json)
  - Documents, hidden Book 2 lines, and Window Title (chunk_docs.json via docs_map.json)

Validation & Build Rules:
  1. JSON format errors (fatal — blocks build unless --force)
  2. Structural tags & key/placeholder preservation (fatal — blocks build unless --force):
     - Engine tags (<vs=...>, <v=...>, <t ...>, </t>, {...}) and unbalanced <>{} brackets
     - Pipe placeholders (|tutorial_inventory|, |game_over_accept|, ...) exact count & content
     - Bracket key labels ([F11], [Esc], [Space], [m], [t], [+], [-], ...) exact count & content
  3. <br/> line-break tag count mismatch (warning only)
  4. Do-not-translate exclusions (from glossary.json '번역하지_않는_것'):
     - Font test strings, developer credits/thanks lists, German promo texts, native language names
       are excluded from translation and kept as original EN.
     - Language selector slot (idx 30029, 30040) is set to "한국어" by the build tool.
  5. Glossary consistency check (warning only, loads docs/glossary.json)
  6. Document Korean word-wrapping (max width 21.0 CJK units) + automatic document.lineCount calculation
  7. Partial build support: untranslated Texts fall back to EN; untranslated Docs keep original cache.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from vis_vbin import (
    LangEntry,
    compress_vbin,
    decompress_vbin,
    extract_vbin_from_vis,
    parse_scripts_table,
    parse_texts_table,
    rebuild_vbin_raw_with_scripts,
    repack_vis3_with_vbin,
    sha256_file,
)

REPO = Path(__file__).resolve().parent.parent
DEFAULT_BACKUP_VIS = REPO / "backup" / "data.vis"
DEFAULT_DEDUP_MAP = REPO / "data" / "dedup_map.json"
DEFAULT_DOCS_MAP = REPO / "data" / "docs_map.json"
DEFAULT_GLOSSARY = REPO / "docs" / "glossary.json"
DEFAULT_INPUT_DIR = REPO / "translations"
DEFAULT_OUT_VIS = REPO / "out" / "data.vis"
DEFAULT_REPORT = REPO / "out" / "build_report.txt"

KO_SLOT = 9  # XX|ZH-HANS
PATCH_MARKER = "한국어"  # never appears in the original VBIN

# Tag & marker regexes
BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
ALL_ANGLE_BRACE_RE = re.compile(r"<[^>]+>|\{[^}]+\}")
PIPE_PLACEHOLDER_RE = re.compile(r"\|[A-Za-z0-9_.-]+\|")
BRACKET_KEY_RE = re.compile(r"\[[^\]\n]{1,20}\]")

DOC_BLOCK_RE = re.compile(
    r'(?P<local>local\s+)?document = \{\}\s*'
    r'document\.lineCount = (?P<lc>-?\d+)\s*'
    r'document\.textLines =\s*\{(?P<lines>.*?)\}\s*'
    r'documents\["ZH-HANS"\]\["(?P<doc_id>[^"]+)"\] = document',
    re.DOTALL,
)
WINDOW_TITLE_ZH_RE = re.compile(
    r'(lang_WindowTitleTable\["ZH-HANS"\]\s*=\s*)"((?:\\.|[^"\\])*)"'
)

LANG_MENU_INDICES = {30029, 30040}
NATIVE_LANG_NAMES = {
    "Deutsch",
    "Français",
    "Español",
    "Italiano",
    "Русский",
    "polski",
    "Türkçe",
}
GERMAN_WORD_RE = re.compile(
    r"\b(?:und|der|die|das|mit|für|von|ein|eine|ist|sind|nicht|jetzt|auch|oder|auf|dem|den|des|zum|zur|über|Vielen|Dank|Kauf)\b"
)
CREDITS_THANKS_KEY_RANGE = range(6941, 7046)
EXTRA_CREDITS_KEYS = {"K07051"}
GERMAN_PROMO_SCENES = {"Other_cbpe", "Other_cbs_promotion_no_client", "Other_cbspe"}

# Document wrapping width matching Visionaire's Asian textBreakAt=21 (full-width units)
DOC_MAX_LINE_WIDTH = 21.0


def extract_br_count(text: str) -> int:
    return len(BR_TAG_RE.findall(text))


def extract_non_br_tags(text: str) -> Counter:
    tags = [t for t in ALL_ANGLE_BRACE_RE.findall(text) if not BR_TAG_RE.fullmatch(t)]
    return Counter(tags)


def extract_pipe_placeholders(text: str) -> Counter:
    return Counter(PIPE_PLACEHOLDER_RE.findall(text))


def extract_bracket_keys(text: str) -> Counter:
    return Counter(BRACKET_KEY_RE.findall(text))


def has_unbalanced_tag_brackets(text: str) -> bool:
    stripped = ALL_ANGLE_BRACE_RE.sub("", text)
    return any(ch in stripped for ch in "<>{}")


def strip_all_markers(text: str) -> str:
    s = ALL_ANGLE_BRACE_RE.sub("", text)
    s = PIPE_PLACEHOLDER_RE.sub("", s)
    s = BRACKET_KEY_RE.sub("", s)
    return s.strip()


def is_excessively_long(en: str, ko: str) -> bool:
    en_c = strip_all_markers(en)
    ko_c = strip_all_markers(ko)
    if not en_c or not ko_c:
        return False
    el = len(en_c)
    kl = len(ko_c)
    if el <= 15:
        return kl > max(int(el * 2.2), el + 12)
    return kl > max(int(el * 1.5), el + 35)


def lua_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "")
        .replace("\n", " ")
    )


def char_visual_width(ch: str) -> float:
    code = ord(ch)
    if code < 128:
        return 0.52
    if ch in "‘’“”·•…–—":
        return 0.65
    return 1.0


def str_visual_width(s: str) -> float:
    return sum(char_visual_width(c) for c in s)


def wrap_korean_document_lines(ko_text: str, max_width: float = DOC_MAX_LINE_WIDTH) -> List[str]:
    """
    Convert a translated document string (with <br/> for line/paragraph breaks)
    into wrapped lines fitting Visionaire's document viewer (~21 CJK chars wide).
    """
    logical_lines = BR_TAG_RE.split(ko_text.replace("\r\n", "\n").replace("\n", "<br/>"))
    # Strip trailing empty lines
    while logical_lines and not logical_lines[-1].strip():
        logical_lines.pop()

    out_lines: List[str] = []
    for raw_line in logical_lines:
        line = raw_line.strip()
        if not line:
            out_lines.append("")
            continue
        words = line.split(" ")
        cur = ""
        for word in words:
            if not word:
                continue
            cand = word if not cur else f"{cur} {word}"
            if str_visual_width(cand) <= max_width:
                cur = cand
            else:
                if cur:
                    out_lines.append(cur)
                    cur = ""
                # If a single word exceeds max_width, break by character
                if str_visual_width(word) > max_width:
                    buf = ""
                    for ch in word:
                        if buf and str_visual_width(buf + ch) > max_width:
                            out_lines.append(buf)
                            buf = ch
                        else:
                            buf += ch
                    cur = buf
                else:
                    cur = word
        if cur:
            out_lines.append(cur)

    # Match Visionaire DocumentCache_ZH-HANS trailing space padding when scrollable
    if len(out_lines) > 12:
        out_lines.append(" ")
    return out_lines


def apply_documents_to_scripts(
    scripts,
    doc_translations: Dict[str, str],
    docs_map: Dict[str, Any],
    window_title_ko: str | None,
) -> Tuple[int, bool]:
    """
    Replace translated documents in DocumentCache_ZH-HANS_1~3.lua and optionally
    update lang_WindowTitleTable["ZH-HANS"] in MLWindowTitle.lua.
    Returns (docs_applied_count, window_title_applied).
    """
    # Group translations by script name -> {doc_id: ko_text}
    by_script: Dict[str, Dict[str, str]] = {}
    for key, ko_text in doc_translations.items():
        meta = docs_map.get(key)
        if not meta or meta.get("type") != "document":
            continue
        by_script.setdefault(meta["zh_script_name"], {})[meta["doc_id"]] = ko_text

    docs_applied = 0
    wt_applied = False

    for sc in scripts:
        if sc.name in by_script:
            doc_map_for_script = by_script[sc.name]
            code = sc.body.replace("<br/>", "\n")

            def repl(m: re.Match) -> str:
                nonlocal docs_applied
                doc_id = m.group("doc_id")
                if doc_id not in doc_map_for_script:
                    return m.group(0)
                ko_text = doc_map_for_script[doc_id]
                wrapped = wrap_korean_document_lines(ko_text)
                line_count = len(wrapped) - 12
                local_kw = m.group("local") or ""
                lines_lua = "\n".join(
                    f'\t[{i}] = "{lua_escape(ln)}",' for i, ln in enumerate(wrapped)
                )
                docs_applied += 1
                return (
                    f"{local_kw}document = {{}}\n"
                    f"document.lineCount = {line_count}\n"
                    f"document.textLines =\n"
                    f"{{\n"
                    f"{lines_lua}\n"
                    f"}}\n"
                    f'documents["ZH-HANS"]["{doc_id}"] = document'
                )

            new_code = DOC_BLOCK_RE.sub(repl, code)
            sc.body = new_code.replace("\n", "<br/>")

        elif sc.name == "lua/globals/MLWindowTitle.lua" and window_title_ko:
            code = sc.body.replace("<br/>", "\n")
            escaped = lua_escape(window_title_ko)
            new_code, n = WINDOW_TITLE_ZH_RE.subn(rf'\1"{escaped}"', code, count=1)
            if n > 0:
                sc.body = new_code.replace("\n", "<br/>")
                wt_applied = True

    return docs_applied, wt_applied


def get_do_not_translate_reason(key: str, info: Dict[str, Any]) -> str:
    en = info.get("en", "")
    scene = info.get("scene", "")
    en_stripped = en.strip()

    if "ÄÖÜ" in en_stripped or "ÀÁÂ" in en_stripped:
        return "글꼴 테스트 문자열"
    if (
        len(en_stripped) >= 4
        and " " not in en_stripped
        and re.fullmatch(r"[A-ZÀ-ÖØ-Þ]+", en_stripped)
        and any(ord(ch) > 127 for ch in en_stripped)
    ):
        return "글꼴 테스트 문자열"

    m_k = re.fullmatch(r"K(\d{5})", key)
    if m_k and (int(m_k.group(1)) in CREDITS_THANKS_KEY_RANGE or key in EXTRA_CREDITS_KEYS):
        return "제작진 이름/감사 목록"
    if "wishes to thank:" in en_stripped.lower() or "THE TEAM WISHES TO THANK" in en_stripped:
        return "제작진 이름/감사 목록"
    if "| " in en_stripped and not PIPE_PLACEHOLDER_RE.search(en_stripped):
        return "제작진 이름 목록"

    if scene in GERMAN_PROMO_SCENES:
        return "독일어 홍보 문구"
    if any(ch in en_stripped for ch in "äöüßÄÖÜ") and len(GERMAN_WORD_RE.findall(en_stripped)) >= 2:
        return "독일어/비영어 문구"

    if en_stripped in NATIVE_LANG_NAMES:
        return "언어 선택 목록 이름"

    return ""


def _parse_korean_variants(ko_spec: str) -> List[str]:
    variants: List[str] = []
    for paren in re.findall(r"\(([^)]+)\)", ko_spec):
        if paren.strip().startswith("예:"):
            continue
        for q in re.findall(r"['‘’\"“”]([가-힣A-Za-z0-9\s]+)['‘’\"“”]", paren):
            q_clean = q.strip()
            if q_clean:
                variants.append(q_clean)

    main_part = re.sub(r"\([^)]*\)", "", ko_spec)
    for part in main_part.split("/"):
        p = part.strip().strip("『』「」'\"“”")
        if not p:
            continue
        if p.endswith("의") and len(p) >= 3:
            variants.append(p[:-1])
        if p.endswith(" 사람") and len(p) >= 4:
            variants.append(p[:-3].strip())
        variants.append(p)

    seen: Set[str] = set()
    out: List[str] = []
    for v in variants:
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _parse_english_variants(en_spec: str) -> List[str]:
    variants: List[str] = []
    for paren in re.findall(r"\(([^)]+)\)", en_spec):
        p = paren.strip()
        if re.fullmatch(r"[A-Za-z][A-Za-z\s-]*", p):
            variants.append(p)
    main_part = re.sub(r"\([^)]*\)", "", en_spec)
    for part in main_part.split("/"):
        p = part.strip()
        if p:
            variants.append(p)
    return variants


def load_glossary_rules(glossary_path: Path) -> List[Tuple[str, re.Pattern, List[str]]]:
    if not glossary_path.exists():
        return []
    with open(glossary_path, "r", encoding="utf-8-sig") as f:
        raw_glossary = json.load(f)

    merged: Dict[str, Tuple[str, bool, List[str]]] = {}
    case_sensitive_sections = {"인물", "지명"}
    target_sections = ("인물", "지명", "직위_신분", "종교_건축_시대", "UI_게임용어")

    for sec in target_sections:
        sec_dict = raw_glossary.get(sec)
        if not isinstance(sec_dict, dict):
            continue
        is_cs = sec in case_sensitive_sections
        for en_spec, ko_spec in sec_dict.items():
            if not isinstance(ko_spec, str):
                continue
            en_vars = _parse_english_variants(en_spec)
            ko_vars = _parse_korean_variants(ko_spec)
            if not en_vars or not ko_vars:
                continue
            for en_term in en_vars:
                if len(en_term) < 3:
                    continue
                norm = en_term if is_cs else en_term.lower()
                if norm in merged:
                    disp, prev_cs, prev_ko = merged[norm]
                    for kv in ko_vars:
                        if kv not in prev_ko:
                            prev_ko.append(kv)
                    merged[norm] = (disp, prev_cs and is_cs, prev_ko)
                else:
                    merged[norm] = (en_term, is_cs, list(ko_vars))

    rules: List[Tuple[str, re.Pattern, List[str]]] = []
    for en_term, is_cs, ko_vars in sorted(merged.values(), key=lambda x: -len(x[0])):
        flags = 0 if is_cs else re.IGNORECASE
        if is_cs:
            pat_str = r"(?<![A-Za-z])" + re.escape(en_term) + r"(?![A-Za-z])"
        else:
            pat_str = r"(?<![A-Za-z])" + re.escape(en_term) + r"s?(?![A-Za-z])"
        rules.append((en_term, re.compile(pat_str, flags), ko_vars))

    return rules


def check_glossary_warnings(
    en: str,
    ko: str,
    rules: List[Tuple[str, re.Pattern, List[str]]],
) -> List[str]:
    if not rules:
        return []
    en_clean = strip_all_markers(en)
    matched_spans: List[Tuple[int, int]] = []
    warnings: List[str] = []

    for en_term, pat, ko_vars in rules:
        found_fresh = False
        for m in pat.finditer(en_clean):
            s, e = m.start(), m.end()
            if any(ms <= s and e <= me for ms, me in matched_spans):
                continue
            matched_spans.append((s, e))
            found_fresh = True
        if found_fresh:
            if not any(kv in ko for kv in ko_vars):
                expected_str = " / ".join(ko_vars[:3])
                warnings.append(f"'{en_term}' → '{expected_str}' 없음")

    return warnings


def set_lang9(rec, new_text: str) -> None:
    for le in rec.langs:
        if le.lang_id == 9:
            le.text = new_text
            return
    rec.langs.append(LangEntry(lang_id=9, text=new_text, speech=""))


# (script, anchor, replacement): each anchor must occur exactly once in the original script.
LUA_PATCHES = [
    # cutscenes: the ZH-HANS slot plays the added Korean subtitle track ("kor") instead of "chi"
    ("lua/globals/MLFunctions.lua",
     'lang_ISOTable["ZH-HANS"] = "Chinese"',
     'lang_ISOTable["ZH-HANS"] = "kor"'),
    # Steam language "Korean" selects the Korean (ZH-HANS) slot on first start
    ("lua/globals/MLFunctions.lua",
     'if shortened == "Tchinese" then shortened = lang_ISOTable["ZH-HANT"] end',
     'if shortened == "Tchinese" then shortened = lang_ISOTable["ZH-HANT"] end\n'
     '  if shortened == "Korean" then shortened = lang_ISOTable["ZH-HANS"] end'),
]


def apply_lua_patches(scripts) -> None:
    by_name = {sc.name: sc for sc in scripts}
    for name, anchor, new in LUA_PATCHES:
        sc = by_name[name]
        code = sc.body.replace("<br/>", "\n")
        if code.count(anchor) != 1:
            raise RuntimeError(f"Lua patch anchor not unique in {name}: {anchor}")
        sc.body = code.replace(anchor, new).replace("\n", "<br/>")


def is_patched_raw(raw: bytes) -> bool:
    return PATCH_MARKER.encode("utf-8") in raw


def is_patched_vis(vis_path: Path) -> bool:
    return is_patched_raw(decompress_vbin(extract_vbin_from_vis(vis_path)[0])[1])


def validate_and_load_chunks(
    input_dir: Path,
    dedup_map: Dict[str, Any],
    docs_map: Dict[str, Any],
    glossary_rules: List[Tuple[str, re.Pattern, List[str]]],
) -> Tuple[
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, List[str]],
    Dict[str, int],
]:
    issues: Dict[str, List[str]] = {
        "json_errors": [],
        "tag_errors": [],
        "br_warnings": [],
        "glossary_warnings": [],
        "empty_warnings": [],
        "length_warnings": [],
        "key_warnings": [],
    }

    excluded_keys: Dict[str, str] = {}
    for k, info in dedup_map.items():
        reason = get_do_not_translate_reason(k, info)
        if reason:
            excluded_keys[k] = reason

    ko_by_key: Dict[str, str] = {}
    doc_ko_by_key: Dict[str, str] = {}
    seen_key_source: Dict[str, str] = {}

    chunk_files = sorted(input_dir.glob("*.json")) if input_dir.exists() else []
    files_loaded = 0
    translated_keys = 0
    translated_docs = 0
    translated_hidden = 0
    translated_wtitle = 0
    empty_keys_in_files = 0

    for path in chunk_files:
        fname = path.name
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception as exc:
            issues["json_errors"].append(f"[{fname}] JSON 구문 오류: {exc}")
            continue

        if not isinstance(data, list):
            issues["json_errors"].append(f"[{fname}] 최상위 구조가 배열([])이 아닙니다.")
            continue

        # Skip cutscene video subtitle chunks (handled by build_videos.py)
        if data and isinstance(data[0], dict) and str(data[0].get("key", "")).startswith("VID_"):
            continue

        files_loaded += 1
        for line_no, item in enumerate(data, start=1):
            if not isinstance(item, dict):
                issues["json_errors"].append(f"[{fname} #{line_no}] 항목이 객체({{}})가 아닙니다.")
                continue
            key = item.get("key")
            if not isinstance(key, str) or not key:
                issues["json_errors"].append(f"[{fname} #{line_no}] 'key' 필드가 없거나 비어 있습니다.")
                continue
            in_dedup = key in dedup_map
            in_docs = key in docs_map
            if not in_dedup and not in_docs:
                issues["key_warnings"].append(f"[{fname} #{line_no}] 알 수 없는 key: {key}")
                continue
            if "ko" not in item or not isinstance(item["ko"], str):
                issues["json_errors"].append(f"[{fname} #{line_no} {key}] 'ko' 필드가 없거나 문자열이 아닙니다.")
                continue

            if key in seen_key_source:
                issues["key_warnings"].append(
                    f"[{fname} #{line_no} {key}] 중복 key (이미 {seen_key_source[key]}에 존재함, 최신 파일 값 사용)"
                )
            seen_key_source[key] = fname

            if in_dedup and key in excluded_keys:
                continue

            en_orig = dedup_map[key]["en"] if in_dedup else docs_map[key]["en"]
            doc_type = docs_map[key]["type"] if in_docs else ""
            ko_text = item["ko"]

            if not ko_text.strip():
                empty_keys_in_files += 1
                issues["empty_warnings"].append(
                    f"[{fname} #{line_no} {key}] 빈 번역 (원문으로 대체됨): {en_orig[:60]}"
                )
                continue

            # 1. Structural tag / placeholder / bracket key checks (fatal)
            tag_problems: List[str] = []

            en_tags = extract_non_br_tags(en_orig)
            ko_tags = extract_non_br_tags(ko_text)
            if en_tags != ko_tags:
                tag_problems.append(f"엔진태그 불일치(원문={dict(en_tags)} vs 번역={dict(ko_tags)})")

            if has_unbalanced_tag_brackets(ko_text) and not has_unbalanced_tag_brackets(en_orig):
                tag_problems.append("태그 괄호(<>{}) 짝 불일치")

            en_pipes = extract_pipe_placeholders(en_orig)
            ko_pipes = extract_pipe_placeholders(ko_text)
            if en_pipes != ko_pipes:
                tag_problems.append(f"|...| 자리표시자 불일치(원문={dict(en_pipes)} vs 번역={dict(ko_pipes)})")

            # Skip [ZH]/[FR] reference prefix check on hidden_text items
            if doc_type != "hidden_text":
                en_keys = extract_bracket_keys(en_orig)
                ko_keys = extract_bracket_keys(ko_text)
                if en_keys != ko_keys:
                    tag_problems.append(f"[키] 표기 불일치(원문={dict(en_keys)} vs 번역={dict(ko_keys)})")

            if tag_problems:
                issues["tag_errors"].append(
                    f"[{fname} #{line_no} {key}] " + "; ".join(tag_problems)
                    + f"\n    EN: {en_orig[:85]}\n    KO: {ko_text[:85]}"
                )
                continue

            # 2. <br/> count mismatch (warning only)
            en_br = extract_br_count(en_orig)
            ko_br = extract_br_count(ko_text)
            if en_br != ko_br:
                issues["br_warnings"].append(
                    f"[{fname} #{line_no} {key}] <br/> 개수 불일치 (원문 {en_br}개 vs 번역 {ko_br}개)\n"
                    f"    EN: {en_orig[:75]}\n    KO: {ko_text[:75]}"
                )

            # 3. Glossary check (warning only; skip hidden_text which uses ZH/FR source)
            if doc_type != "hidden_text":
                gl_warns = check_glossary_warnings(en_orig, ko_text, glossary_rules)
                if gl_warns:
                    issues["glossary_warnings"].append(
                        f"[{fname} #{line_no} {key}] 용어집 불일치: " + ", ".join(gl_warns)
                        + f"\n    EN: {en_orig[:75]}\n    KO: {ko_text[:75]}"
                    )

            # 4. Length warning check (skip hidden_text & long multi-paragraph documents)
            if doc_type not in ("hidden_text", "document"):
                if is_excessively_long(en_orig, ko_text):
                    issues["length_warnings"].append(
                        f"[{fname} #{line_no} {key}] 길이 초과 주의 (EN {len(strip_all_markers(en_orig))}자 -> KO {len(strip_all_markers(ko_text))}자)\n"
                        f"    EN: {en_orig[:70]}\n    KO: {ko_text[:70]}"
                    )

            if in_dedup:
                ko_by_key[key] = ko_text
                translated_keys += 1
            else:
                doc_ko_by_key[key] = ko_text
                if doc_type == "document":
                    translated_docs += 1
                elif doc_type == "hidden_text":
                    translated_hidden += 1
                elif doc_type == "window_title":
                    translated_wtitle += 1

    translatable_total = len(dedup_map) - len(excluded_keys)
    total_docs_in_map = sum(1 for v in docs_map.values() if v.get("type") == "document")
    total_hidden_in_map = sum(1 for v in docs_map.values() if v.get("type") == "hidden_text")
    counts = {
        "chunk_files_found": len(chunk_files),
        "chunk_files_loaded": files_loaded,
        "total_unique_keys": len(dedup_map),
        "excluded_keys_total": len(excluded_keys),
        "translatable_total": translatable_total,
        "translated_keys": translated_keys,
        "empty_keys_in_files": empty_keys_in_files,
        "untranslated_keys": translatable_total - translated_keys,
        "glossary_rule_count": len(glossary_rules),
        "total_docs": total_docs_in_map,
        "translated_docs": translated_docs,
        "total_hidden": total_hidden_in_map,
        "translated_hidden": translated_hidden,
        "translated_wtitle": translated_wtitle,
    }
    return ko_by_key, doc_ko_by_key, excluded_keys, issues, counts


def format_report(
    counts: Dict[str, int],
    issues: Dict[str, List[str]],
    excluded_keys: Dict[str, str],
    applied_records: int,
    preserved_records: int,
    fallback_records: int,
    docs_applied: int,
    hidden_applied: int,
    wt_applied: bool,
    out_vis: Path | None,
) -> str:
    lines: List[str] = []
    lines.append("============================================================")
    lines.append("  The Pillars of the Earth 한글패치 빌드 검사 보고서")
    lines.append("============================================================")
    lines.append(f"입력 청크 파일 수  : {counts['chunk_files_found']}개 (정상 로드 {counts['chunk_files_loaded']}개)")
    pct = (counts["translated_keys"] * 100.0 / counts["translatable_total"]) if counts["translatable_total"] else 0.0
    lines.append(
        f"고유 대사 번역률   : {counts['translated_keys']:,} / {counts['translatable_total']:,} ({pct:.1f}%)"
    )
    if counts["total_docs"] > 0:
        lines.append(
            f"문서 / 숨은대사    : 문서 {counts['translated_docs']}/{counts['total_docs']}개 | "
            f"숨은 대사 {counts['translated_hidden']}/{counts['total_hidden']}줄 | "
            f"창 제목 {'반영' if counts['translated_wtitle'] else '미번역'}"
        )
    excl_breakdown = Counter(excluded_keys.values())
    excl_desc = ", ".join(f"{k} {v}건" for k, v in excl_breakdown.most_common())
    lines.append(f"번역 제외(원문유지): {counts['excluded_keys_total']:,}개 고유 문장 ({excl_desc})")
    lines.append(
        f"미번역(영어 대체)  : {counts['untranslated_keys']:,}개 고유 문장 (파일 내 빈 번역 {counts['empty_keys_in_files']:,}건 포함)"
    )
    lines.append(f"적용된 용어집 규칙 : {counts['glossary_rule_count']}개 단어")
    if out_vis is not None:
        lines.append(
            f"VBIN 적용 레코드   : 한글 {applied_records + hidden_applied:,}줄 (숨은대사 {hidden_applied}줄 포함) / "
            f"문서 {docs_applied}개 / 창제목 {'O' if wt_applied else 'X'} / "
            f"번역제외 {preserved_records:,}줄 / 영어대체 {fallback_records:,}줄"
        )
        lines.append(f"생성된 패치 파일   : {out_vis}")
    lines.append("")
    lines.append("[검사 요약]")
    lines.append(f"  - JSON 형식 오류         : {len(issues['json_errors'])}건 (빌드 차단)")
    lines.append(f"  - 태그/|...|/[키] 오류   : {len(issues['tag_errors'])}건 (빌드 차단)")
    lines.append(f"  - <br/> 개수 불일치 경고 : {len(issues['br_warnings'])}건")
    lines.append(f"  - 용어집 불일치 경고     : {len(issues['glossary_warnings'])}건")
    lines.append(f"  - 길이 초과 경고         : {len(issues['length_warnings'])}건")
    lines.append(f"  - 빈 번역 경고           : {len(issues['empty_warnings'])}건")
    lines.append(f"  - 키/중복 경고           : {len(issues['key_warnings'])}건")

    sections = [
        ("JSON 형식 오류 (수정 필요)", issues["json_errors"], 50),
        ("태그 / |...| 자리표시자 / [키] 표기 오류 (수정 필요)", issues["tag_errors"], 50),
        ("<br/> 개수 불일치 경고", issues["br_warnings"], 50),
        ("용어집 불일치 경고 (확인 권장)", issues["glossary_warnings"], 80),
        ("길이 초과 경고 (인게임 잘림 확인 권장)", issues["length_warnings"], 50),
        ("키/중복 경고", issues["key_warnings"], 30),
        ("빈 번역 경고 (원문으로 자동 대체됨)", issues["empty_warnings"], 30),
    ]
    for title, items, limit in sections:
        if not items:
            continue
        lines.append("")
        lines.append(f"--- {title} (총 {len(items)}건) ---")
        for msg in items[:limit]:
            lines.append("  " + msg)
        if len(items) > limit:
            lines.append(f"  ... 외 {len(items) - limit}건 생략")

    return "\n".join(lines) + "\n"


def build_patch(
    backup_vis: Path,
    dedup_map_path: Path,
    docs_map_path: Path,
    glossary_path: Path,
    input_dir: Path,
    out_vis: Path,
    report_path: Path,
    check_only: bool = False,
    force: bool = False,
) -> int:
    if not dedup_map_path.exists():
        print(f"[오류] dedup_map.json을 찾을 수 없습니다: {dedup_map_path}")
        return 1

    with open(dedup_map_path, "r", encoding="utf-8") as f:
        dedup_map = json.load(f)

    docs_map: Dict[str, Any] = {}
    if docs_map_path.exists():
        with open(docs_map_path, "r", encoding="utf-8") as f:
            docs_map = json.load(f)

    glossary_rules = load_glossary_rules(glossary_path)
    ko_by_key, doc_ko_by_key, excluded_keys, issues, counts = validate_and_load_chunks(
        input_dir, dedup_map, docs_map, glossary_rules
    )

    has_fatal = bool(issues["json_errors"] or issues["tag_errors"])
    if check_only or (has_fatal and not force):
        report_text = format_report(counts, issues, excluded_keys, 0, 0, 0, 0, 0, False, None)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_text, encoding="utf-8")
        print(report_text)
        if has_fatal:
            print(f"[중단] 심각 오류(JSON/태그/자리표시자/키표기)가 있어 빌드를 중단했습니다. 보고서: {report_path}")
            return 2
        return 0

    # Parse both Texts and Scripts tables from backup data.vis
    vbin_blob, _ = extract_vbin_from_vis(backup_vis)
    header_field, orig_raw = decompress_vbin(vbin_blob)
    if is_patched_raw(orig_raw):
        raise ValueError(f"이미 한글패치가 적용된 data.vis입니다. 원본 파일로 빌드해야 합니다: {backup_vis}")
    t_start, t_end, records = parse_texts_table(orig_raw)
    s_start, s_end, scripts = parse_scripts_table(orig_raw)

    applied_records = 0
    preserved_records = 0
    fallback_records = 0

    for key, info in dedup_map.items():
        indices = info["indices"]
        en_orig = info["en"]
        if key in excluded_keys:
            for idx in indices:
                set_lang9(records[idx], en_orig)
                preserved_records += 1
        elif key in ko_by_key:
            ko_text = ko_by_key[key]
            for idx in indices:
                set_lang9(records[idx], ko_text)
                applied_records += 1
        else:
            for idx in indices:
                set_lang9(records[idx], en_orig)
                fallback_records += 1

    # Apply 16 hidden Texts records if translated
    hidden_applied = 0
    window_title_ko: str | None = None
    for key, ko_text in doc_ko_by_key.items():
        meta = docs_map.get(key)
        if not meta:
            continue
        if meta.get("type") == "hidden_text":
            set_lang9(records[meta["index"]], ko_text)
            hidden_applied += 1
        elif meta.get("type") == "window_title":
            window_title_ko = ko_text

    # Apply translated documents & window title to Scripts table
    docs_applied, wt_applied = apply_documents_to_scripts(
        scripts, doc_ko_by_key, docs_map, window_title_ko
    )

    apply_lua_patches(scripts)

    # Language menu label "简体中文" -> "한국어"
    for lidx in LANG_MENU_INDICES:
        set_lang9(records[lidx], PATCH_MARKER)

    new_raw = rebuild_vbin_raw_with_scripts(
        orig_raw, t_start, t_end, records, s_start, s_end, scripts
    )
    new_vbin = compress_vbin(header_field, new_raw)
    repack_vis3_with_vbin(backup_vis, new_vbin, out_vis)

    report_text = format_report(
        counts,
        issues,
        excluded_keys,
        applied_records,
        preserved_records,
        fallback_records,
        docs_applied,
        hidden_applied,
        wt_applied,
        out_vis,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8")
    print(report_text)
    print(f"생성 완료 SHA-256: {sha256_file(out_vis)}")
    print(f"보고서 저장 위치 : {report_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate translated chunks and build patched data.vis")
    parser.add_argument("--vis", type=Path, default=DEFAULT_BACKUP_VIS, help="Backup original data.vis")
    parser.add_argument("--map", type=Path, default=DEFAULT_DEDUP_MAP, help="dedup_map.json path")
    parser.add_argument("--docs-map", type=Path, default=DEFAULT_DOCS_MAP, help="docs_map.json path")
    parser.add_argument("--glossary", type=Path, default=DEFAULT_GLOSSARY, help="glossary.json path")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_DIR, help="Folder with translated chunk JSONs")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_VIS, help="Output patched data.vis path")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Validation report path")
    parser.add_argument("--check-only", action="store_true", help="Only validate without building data.vis")
    parser.add_argument("--force", action="store_true", help="Build even if fatal errors exist (skipping bad entries)")
    args = parser.parse_args()
    return build_patch(
        backup_vis=args.vis,
        dedup_map_path=args.map,
        docs_map_path=args.docs_map,
        glossary_path=args.glossary,
        input_dir=args.input,
        out_vis=args.out,
        report_path=args.report,
        check_only=args.check_only,
        force=args.force,
    )


if __name__ == "__main__":
    sys.exit(main())
