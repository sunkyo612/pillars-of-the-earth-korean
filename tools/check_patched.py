"""
Sanity-check a patched data.vis against the original:
  - only the Simplified Chinese slot (lang_id 9) changed; every other language is byte-identical
  - the language menu label is "한국어"
  - translated documents and the Lua patches are present

usage: python check_patched.py ORIGINAL.vis PATCHED.vis
"""

import sys

from build_patch import KO_SLOT, LANG_MENU_INDICES, LUA_PATCHES, PATCH_MARKER
from vis_vbin import decompress_vbin, extract_vbin_from_vis, parse_scripts_table, parse_texts_table


def load(path):
    return decompress_vbin(extract_vbin_from_vis(path)[0])[1]


def has_hangul(s):
    return any("가" <= c <= "힣" for c in s)


def main(orig_path, new_path):
    a, b = load(orig_path), load(new_path)

    ra, rb = parse_texts_table(a)[2], parse_texts_table(b)[2]
    assert len(ra) == len(rb)
    korean = 0
    for x, y in zip(ra, rb):
        old = [(l.lang_id, l.text, l.speech) for l in x.langs if l.lang_id != KO_SLOT]
        new = [(l.lang_id, l.text, l.speech) for l in y.langs if l.lang_id != KO_SLOT]
        assert old == new, f"record {x.index}: a language other than slot {KO_SLOT} changed"
        korean += any(l.lang_id == KO_SLOT and has_hangul(l.text) for l in y.langs)
    for i in LANG_MENU_INDICES:
        assert any(l.lang_id == KO_SLOT and l.text == PATCH_MARKER for l in rb[i].langs)

    sb = {s.name: s.body.replace("<br/>", "\n") for s in parse_scripts_table(b)[2]}
    for name, _, new in LUA_PATCHES:
        assert new in sb[name], f"Lua patch missing in {name}"
    docs = sum(has_hangul(sb[n]) for n in sb if "DocumentCache_ZH-HANS" in n)
    assert docs == 3, f"{docs} of 3 ZH-HANS document caches contain Korean"
    assert has_hangul(sb["lua/globals/MLWindowTitle.lua"])

    print(f"OK: {korean:,} Korean text records, other languages intact, documents and Lua patched")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
