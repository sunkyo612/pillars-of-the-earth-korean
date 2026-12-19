"""
Core parser/serializer for The Pillars of the Earth (Visionaire Studio 5)
data.vis (VIS3 archive) and VBIN Texts table.

Pure Python 3 standard library only (zero third-party dependencies).
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VIS3_MAGIC = b"VIS3"
VIS3_TOC_KEY = b"216dd6c65e471ca4"
VBIN_MAGIC = b"VBIN"
VBIN_TABLE_SEP = b"\xb5\x4a\x05\x06"
VBIN_ZLIB_LEVEL = 6

# Visionaire language IDs observed in The Pillars of the Earth
LANG_NAMES: Dict[int, str] = {
    0: "DE|DE",
    1: "EN|EN",
    2: "XX|FR",
    3: "XX|IT",
    4: "XX|ES",
    5: "XX|RU",
    8: "BackupLanguage",
    9: "XX|ZH-HANS",
    10: "XX|ZH-HANT",
    11: "XX|PL",
    12: "XX|TR",
}


@dataclass
class VisEntry:
    index: int
    offset: int
    packed_size: int
    unpacked_size: int
    flags: int


@dataclass
class LangEntry:
    lang_id: int
    text: str
    speech: str


@dataclass
class TextRecord:
    index: int
    name: str
    rec_id: int
    parent_id: int
    owner_table_id: int
    langs: List[LangEntry]


@dataclass
class ScriptRecord:
    index: int
    name: str
    rec_id: int
    parent_id: int
    owner_table_id: int
    body: str
    extra: int


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha256_file(path: Path | str, chunk_size: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().upper()


def _xor_toc(data: bytes, key: bytes = VIS3_TOC_KEY) -> bytes:
    klen = len(key)
    out = bytearray(len(data))
    for i, b in enumerate(data):
        out[i] = b ^ key[i % klen]
    return bytes(out)


def read_vis3_toc(vis_path: Path | str) -> Tuple[List[VisEntry], int]:
    """Read and decrypt the VIS3 table of contents. Returns (entries, data_start)."""
    with open(vis_path, "rb") as f:
        header = f.read(8)
        if len(header) < 8 or header[:4] != VIS3_MAGIC:
            raise ValueError(f"Not a valid VIS3 archive: {vis_path}")
        count = struct.unpack(">I", header[4:8])[0]
        toc_len = 3 + count * 16 + 3
        enc_toc = f.read(toc_len)
        if len(enc_toc) != toc_len:
            raise ValueError("Truncated VIS3 TOC")

    dec = _xor_toc(enc_toc)
    if dec[:3] != b"HDR" or dec[-3:] != b"END":
        raise ValueError("VIS3 TOC decryption failed (HDR/END marker mismatch)")

    entries: List[VisEntry] = []
    pos = 3
    for idx in range(count):
        off, psiz, usiz, flg = struct.unpack_from(">IIII", dec, pos)
        pos += 16
        entries.append(VisEntry(idx, off, psiz, usiz, flg))

    data_start = 8 + toc_len
    return entries, data_start


def find_vbin_entry(vis_path: Path | str, entries: List[VisEntry], data_start: int) -> VisEntry:
    """Locate the VBIN entry inside data.vis (typically the last entry, #3062)."""
    with open(vis_path, "rb") as f:
        for entry in reversed(entries):
            if entry.packed_size >= 16:
                f.seek(data_start + entry.offset)
                if f.read(4) == VBIN_MAGIC:
                    return entry
    raise ValueError("No VBIN entry found inside VIS3 archive")


def extract_vbin_from_vis(vis_path: Path | str) -> Tuple[bytes, VisEntry]:
    """Extract the raw VBIN blob (including 16-byte VBIN header) from data.vis."""
    entries, data_start = read_vis3_toc(vis_path)
    vbin_entry = find_vbin_entry(vis_path, entries, data_start)
    with open(vis_path, "rb") as f:
        f.seek(data_start + vbin_entry.offset)
        vbin_blob = f.read(vbin_entry.packed_size)
    return vbin_blob, vbin_entry


def decompress_vbin(vbin_blob: bytes) -> Tuple[int, bytes]:
    """
    Parse 16-byte VBIN header and decompress zlib payload.
    Returns (header_field_u32, raw_bytes).
    """
    if len(vbin_blob) < 16 or vbin_blob[:4] != VBIN_MAGIC:
        raise ValueError("Invalid VBIN magic")
    _, header_field, raw_len, comp_len = struct.unpack_from("<4sIII", vbin_blob, 0)
    payload = vbin_blob[16:]
    if len(payload) != comp_len:
        raise ValueError(f"VBIN compressed length mismatch: header={comp_len}, actual={len(payload)}")
    raw = zlib.decompress(payload)
    if len(raw) != raw_len:
        raise ValueError(f"VBIN decompressed length mismatch: header={raw_len}, actual={len(raw)}")
    return header_field, raw


def compress_vbin(header_field: int, raw: bytes, level: int = VBIN_ZLIB_LEVEL) -> bytes:
    """Compress raw VBIN payload with zlib and prepend 16-byte VBIN header."""
    comp = zlib.compress(raw, level)
    hdr = struct.pack("<4sIII", VBIN_MAGIC, header_field, len(raw), len(comp))
    return hdr + comp


def _read_vbin_str(buf: bytes, pos: int) -> Tuple[str, int]:
    slen = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    if slen == 0:
        return "", pos
    if buf[pos + slen - 1] != 0:
        raise ValueError(f"Expected null-terminated string at 0x{pos:X}")
    text = buf[pos : pos + slen - 1].decode("utf-8")
    return text, pos + slen


def _write_vbin_str(out: bytearray, text: str) -> None:
    if not text:
        out.extend(struct.pack("<I", 0))
        return
    enc = text.encode("utf-8")
    out.extend(struct.pack("<I", len(enc) + 1))
    out.extend(enc)
    out.append(0)


def locate_texts_table(raw: bytes) -> Tuple[int, int, int]:
    """
    Locate the VBIN Texts table dynamically via B5 4A 05 06 separator.
    Returns (table_data_start, table_data_end, record_count).
    Note: table_data_start points right after [sep(4) + count(4)].
    """
    search_pos = 0
    while True:
        sep = raw.find(VBIN_TABLE_SEP, search_pos)
        if sep < 0:
            break
        search_pos = sep + 4
        if sep + 12 > len(raw):
            continue
        count = struct.unpack_from("<I", raw, sep + 4)[0]
        if count < 1000:
            continue
        # Check if first record starts with "Id: 0 - "
        first_len = struct.unpack_from("<I", raw, sep + 8)[0]
        if 8 <= first_len <= 1000 and sep + 12 + first_len <= len(raw):
            if raw[sep + 12 : sep + 16] == b"Id: ":
                # Walk all records to verify exact alignment with next separator
                pos = sep + 8
                ok = True
                for _ in range(count):
                    if pos + 20 > len(raw):
                        ok = False
                        break
                    nlen = struct.unpack_from("<I", raw, pos)[0]
                    pos += 4 + nlen + 12
                    if pos + 4 > len(raw):
                        ok = False
                        break
                    lcnt = struct.unpack_from("<I", raw, pos)[0]
                    pos += 4
                    if lcnt > 64:
                        ok = False
                        break
                    for _ in range(lcnt):
                        if pos + 4 > len(raw):
                            ok = False
                            break
                        tlen = struct.unpack_from("<I", raw, pos)[0]
                        pos += 4 + tlen
                        if pos + 4 > len(raw):
                            ok = False
                            break
                        slen = struct.unpack_from("<I", raw, pos)[0]
                        pos += 4 + slen + 4
                    if not ok:
                        break
                if ok and pos + 4 <= len(raw) and raw[pos : pos + 4] == VBIN_TABLE_SEP:
                    return sep + 8, pos, count
    raise ValueError("Could not locate valid Texts table inside VBIN")


def parse_texts_table(raw: bytes) -> Tuple[int, int, List[TextRecord]]:
    """Parse all TextRecord entries from decompressed VBIN bytes."""
    start, end, count = locate_texts_table(raw)
    pos = start
    records: List[TextRecord] = []
    for idx in range(count):
        name, pos = _read_vbin_str(raw, pos)
        rec_id, parent_id, owner_table_id, lcnt = struct.unpack_from("<IIiI", raw, pos)
        pos += 16
        langs: List[LangEntry] = []
        for _ in range(lcnt):
            txt, pos = _read_vbin_str(raw, pos)
            sp, pos = _read_vbin_str(raw, pos)
            lid = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            langs.append(LangEntry(lid, txt, sp))
        records.append(TextRecord(idx, name, rec_id, parent_id, owner_table_id, langs))
    if pos != end:
        raise ValueError(f"Texts table parse mismatch: ended at 0x{pos:X}, expected 0x{end:X}")
    return start, end, records


def serialize_texts_table(records: List[TextRecord]) -> bytes:
    """Serialize a list of TextRecord entries back into exact VBIN binary bytes."""
    out = bytearray()
    for rec in records:
        _write_vbin_str(out, rec.name)
        out.extend(
            struct.pack("<IIiI", rec.rec_id, rec.parent_id, rec.owner_table_id, len(rec.langs))
        )
        for le in rec.langs:
            _write_vbin_str(out, le.text)
            _write_vbin_str(out, le.speech)
            out.extend(struct.pack("<I", le.lang_id))
    return bytes(out)


def rebuild_vbin_raw(orig_raw: bytes, start: int, end: int, records: List[TextRecord]) -> bytes:
    """Splice re-serialized Texts table back into the VBIN raw byte stream."""
    new_table = serialize_texts_table(records)
    # Keep prefix up to [sep(4)] + update record count(4) + new_table + suffix
    prefix_before_count = orig_raw[: start - 4]
    count_bytes = struct.pack("<I", len(records))
    suffix = orig_raw[end:]
    return prefix_before_count + count_bytes + new_table + suffix


def locate_scripts_table(raw: bytes) -> Tuple[int, int, int]:
    """
    Locate the VBIN Scripts table dynamically via B5 4A 05 06 separator.
    Returns (table_data_start, table_data_end, record_count).
    """
    search_pos = 0
    while True:
        sep = raw.find(VBIN_TABLE_SEP, search_pos)
        if sep < 0:
            break
        search_pos = sep + 4
        if sep + 12 > len(raw):
            continue
        count = struct.unpack_from("<I", raw, sep + 4)[0]
        if not (100 <= count <= 5000):
            continue
        first_len = struct.unpack_from("<I", raw, sep + 8)[0]
        if 8 <= first_len <= 200 and sep + 12 + first_len <= len(raw):
            if b"game" in raw[sep + 12 : sep + 12 + first_len]:
                pos = sep + 8
                ok = True
                found_doc_cache = False
                for _ in range(count):
                    if pos + 24 > len(raw):
                        ok = False
                        break
                    nlen = struct.unpack_from("<I", raw, pos)[0]
                    if nlen > 5000 or pos + 4 + nlen + 16 > len(raw):
                        ok = False
                        break
                    if b"DocumentCache_" in raw[pos + 4 : pos + 4 + nlen]:
                        found_doc_cache = True
                    pos += 4 + nlen + 12
                    blen = struct.unpack_from("<I", raw, pos)[0]
                    if blen > 2_000_000 or pos + 4 + blen + 4 > len(raw):
                        ok = False
                        break
                    pos += 4 + blen + 4
                if ok and found_doc_cache and pos + 4 <= len(raw) and raw[pos : pos + 4] == VBIN_TABLE_SEP:
                    return sep + 8, pos, count
    raise ValueError("Could not locate valid Scripts table inside VBIN")


def parse_scripts_table(raw: bytes) -> Tuple[int, int, List[ScriptRecord]]:
    """Parse all ScriptRecord entries from decompressed VBIN bytes."""
    start, end, count = locate_scripts_table(raw)
    pos = start
    scripts: List[ScriptRecord] = []
    for idx in range(count):
        name, pos = _read_vbin_str(raw, pos)
        rec_id, parent_id, owner_table_id = struct.unpack_from("<IIi", raw, pos)
        pos += 12
        body, pos = _read_vbin_str(raw, pos)
        extra = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        scripts.append(ScriptRecord(idx, name, rec_id, parent_id, owner_table_id, body, extra))
    if pos != end:
        raise ValueError(f"Scripts table parse mismatch: ended at 0x{pos:X}, expected 0x{end:X}")
    return start, end, scripts


def serialize_scripts_table(scripts: List[ScriptRecord]) -> bytes:
    """Serialize ScriptRecord entries back into exact VBIN binary bytes."""
    out = bytearray()
    for sc in scripts:
        _write_vbin_str(out, sc.name)
        out.extend(struct.pack("<IIi", sc.rec_id, sc.parent_id, sc.owner_table_id))
        _write_vbin_str(out, sc.body)
        out.extend(struct.pack("<I", sc.extra))
    return bytes(out)


def rebuild_vbin_raw_with_scripts(
    orig_raw: bytes,
    texts_start: int,
    texts_end: int,
    texts_records: List[TextRecord],
    scripts_start: int,
    scripts_end: int,
    scripts_records: List[ScriptRecord],
) -> bytes:
    """
    Splice BOTH re-serialized Texts and Scripts tables back into the VBIN raw stream.
    Assumes Texts table precedes Scripts table (0x05EE7FFD < 0x07A35641).
    """
    if not (texts_start < texts_end <= scripts_start - 8 < scripts_end):
        raise ValueError("Unexpected table ordering between Texts and Scripts")
    new_texts = serialize_texts_table(texts_records)
    new_scripts = serialize_scripts_table(scripts_records)
    return (
        orig_raw[: texts_start - 4]
        + struct.pack("<I", len(texts_records))
        + new_texts
        + orig_raw[texts_end : scripts_start - 4]
        + struct.pack("<I", len(scripts_records))
        + new_scripts
        + orig_raw[scripts_end:]
    )


def repack_vis3_with_vbin(
    orig_vis_path: Path | str,
    new_vbin_blob: bytes,
    output_vis_path: Path | str,
    replace_entries: Optional[Dict[int, bytes]] = None,
) -> None:
    """
    Repack a VIS3 archive replacing the VBIN entry (and optionally other entries such as fonts).
    Writes cleanly to output_vis_path without modifying orig_vis_path.
    """
    orig_vis_path = Path(orig_vis_path)
    output_vis_path = Path(output_vis_path)
    if orig_vis_path.resolve() == output_vis_path.resolve():
        raise ValueError("Refusing to overwrite original data.vis in-place")

    entries, data_start = read_vis3_toc(orig_vis_path)
    vbin_entry = find_vbin_entry(orig_vis_path, entries, data_start)

    replacements: Dict[int, bytes] = dict(replace_entries or {})
    replacements[vbin_entry.index] = new_vbin_blob

    # Fast path when only the very last entry (VBIN) is replaced
    only_last = (
        len(replacements) == 1
        and vbin_entry.index == len(entries) - 1
    )

    new_entries: List[VisEntry] = []
    cur_off = 0
    for e in entries:
        if e.index in replacements:
            new_size = len(replacements[e.index])
            new_entries.append(VisEntry(e.index, cur_off, new_size, new_size, e.flags))
            cur_off += new_size
        else:
            new_entries.append(VisEntry(e.index, cur_off, e.packed_size, e.unpacked_size, e.flags))
            cur_off += e.packed_size

    # Build decrypted TOC and encrypt with XOR key
    toc_buf = bytearray()
    toc_buf.extend(b"HDR")
    for e in new_entries:
        toc_buf.extend(struct.pack(">IIII", e.offset, e.packed_size, e.unpacked_size, e.flags))
    toc_buf.extend(b"END")
    enc_toc = _xor_toc(bytes(toc_buf))

    output_vis_path.parent.mkdir(parents=True, exist_ok=True)
    with open(orig_vis_path, "rb") as src, open(output_vis_path, "wb") as dst:
        # Header + encrypted TOC
        dst.write(VIS3_MAGIC)
        dst.write(struct.pack(">I", len(new_entries)))
        dst.write(enc_toc)

        if only_last:
            # Copy all preceding payload bytes in one fast streamed copy
            src.seek(data_start)
            remaining = vbin_entry.offset
            chunk_size = 4 * 1024 * 1024
            while remaining > 0:
                chunk = src.read(min(chunk_size, remaining))
                if not chunk:
                    raise EOFError("Unexpected EOF copying VIS3 payload")
                dst.write(chunk)
                remaining -= len(chunk)
            dst.write(new_vbin_blob)
        else:
            # Generic per-entry copy/replace (supports font replacement too)
            for e in entries:
                if e.index in replacements:
                    dst.write(replacements[e.index])
                else:
                    src.seek(data_start + e.offset)
                    remaining = e.packed_size
                    while remaining > 0:
                        chunk = src.read(min(4 * 1024 * 1024, remaining))
                        if not chunk:
                            raise EOFError(f"Unexpected EOF copying entry #{e.index}")
                        dst.write(chunk)
                        remaining -= len(chunk)
