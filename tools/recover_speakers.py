"""
Fill empty or 'Object' 'speaker' fields in chunks/*.json from data.vis action records.

Each spoken line is referenced by an action named
"Display [background ]text by character 'X'"; the referenced text id follows
the action's name. Only empty/'Object' speakers are filled (Object rows are kept
when no character is found); key/scene/en/ko stay as-is.

Usage (from the project folder): python tools/recover_speakers.py [backup/data.vis]
"""

from __future__ import annotations

import glob
import json
import re
import struct
import sys
from collections import Counter, defaultdict

from prepare_chunks import clean_speaker
from vis_vbin import decompress_vbin, extract_vbin_from_vis, locate_texts_table

ACTION_RE = re.compile(rb"Display (?:background )?text by character '([^'\x00]+)'\x00")


def main() -> None:
    vis_path = sys.argv[1] if len(sys.argv) > 1 else "backup/data.vis"
    _, raw = decompress_vbin(extract_vbin_from_vis(vis_path)[0])
    texts_start, texts_end, _ = locate_texts_table(raw)

    chars_by_text_id = defaultdict(set)
    for m in ACTION_RE.finditer(raw):
        p = m.end()
        if texts_start <= p < texts_end:
            continue
        _id, _x, marker, _y, text_id = struct.unpack_from("<IIiII", raw, p)
        if marker == -1:
            chars_by_text_id[text_id].add(clean_speaker(m.group(1).decode()))

    dedup_map = json.load(open("extracted/dedup_map.json", encoding="utf-8"))
    records = json.load(open("extracted/vbin_texts_full.json", encoding="utf-8"))["records"]
    id_by_index = {r["index"]: r["id"] for r in records}

    filled = 0
    for path in sorted(glob.glob("chunks/chunk_0[0-9][0-9].json")):
        data = json.load(open(path, encoding="utf-8"))
        n = 0
        for row in data:
            if row["speaker"].strip() not in ("", "Object"):
                continue
            votes = Counter()
            for i in dedup_map[row["key"]]["indices"]:
                votes.update(chars_by_text_id.get(id_by_index[i], ()))
            if votes:
                top = max(votes.values())
                row["speaker"] = " / ".join(sorted(c for c, v in votes.items() if v == top))
                n += 1
        if n:
            # Keep the original file format: 2-space indent, CRLF, no trailing newline
            text = json.dumps(data, ensure_ascii=False, indent=2).replace("\n", "\r\n")
            open(path, "wb").write(text.encode("utf-8"))
            filled += n
    print(f"filled {filled} speakers")


if __name__ == "__main__":
    main()
