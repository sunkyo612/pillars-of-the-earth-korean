"""
Extract proper noun and medieval/religious/architectural glossary candidates
from the deduplicated English texts of The Pillars of the Earth.

Outputs:
  glossary_candidates.csv (UTF-8 BOM)
  Columns: 영어,종류,등장횟수,예문
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Set, Tuple

REPO = Path(__file__).resolve().parent.parent

DEDUP_MAP = REPO / "data" / "dedup_map.json"
OUT_CSV = REPO / "work" / "glossary_candidates.csv"

# Known domain vocabularies for accurate classification
KNOWN_PERSONS: Set[str] = {
    "Tom", "Tom Builder", "Philip", "Prior Philip", "Jack", "Jack Jackson",
    "Aliena", "Agnes", "Alfred", "Martha", "Ellen", "William", "William Hamleigh",
    "Waleran", "Waleran Bigod", "Bishop Waleran", "Remigius", "Cuthbert",
    "Francis", "Richard", "Bartholomew", "Earl Bartholomew", "Percy", "Percy Hamleigh",
    "Regan", "Regan Hamleigh", "Jonathan", "Johnny", "Johnny Eightpence",
    "Stephen", "King Stephen", "Maud", "Empress Maud", "Henry", "King Henry",
    "Robert", "Earl Robert", "Milius", "Andrew", "Paul", "Thomas", "Walter",
    "James", "Prior James", "Peter", "Ralph", "Father Ralph", "Matthew",
    "Elizabeth", "Simon", "Uncle Simon", "Meg", "Otto", "Timothy", "Anthony",
    "Gregory", "Luke", "Mark", "John", "Eustace", "Geoffrey", "Theobald",
    "Adolphus", "Saint Adolphus", "St. Adolphus", "St. John", "St. Michael",
    "God", "Lord", "Jesus", "Christ", "Virgin Mary", "Mary", "Satan", "Devil",
    "Butcher", "The Butcher", "Naima", "Fulk", "Alan", "Roger", "Hugh",
    "Nicholas", "Anselm", "Gilbert", "Wigelm", "Ben", "Bess", "Gwen", "Sally",
}

KNOWN_PLACES: Set[str] = {
    "Kingsbridge", "Kingsbridge Priory", "Shiring", "Shiring Castle",
    "Winchester", "Earlscastle", "Lincoln", "London", "Gloucester",
    "Salisbury", "Exeter", "Oxford", "Canterbury", "York", "Bristol",
    "England", "English", "France", "French", "Normandy", "Norman",
    "Spain", "Spanish", "Toledo", "Santiago", "Compostela", "Camino de Santiago",
    "Paris", "Saint-Denis", "St. Denis", "Chartres", "Rome", "Jerusalem",
    "Outhen", "Melcombe", "Hamleigh", "Huntleigh", "Haystead",
    "St. John-in-the-Forest", "St. John in the Forest", "West Gate",
    "The Boar", "Chequer", "Lazy Mare", "Holy Land", "Wales", "Welsh",
    "Scotland", "Scottish", "Flanders", "Flemish", "Aquitaine", "Anjou",
    "Thames", "Severn", "Channel",
}

KNOWN_TITLES: List[str] = [
    "Prior", "Sub-prior", "Subprior", "Bishop", "Archbishop", "Abbot", "Abbess",
    "Archdeacon", "Deacon", "Priest", "Monk", "Novice", "Friar", "Brother",
    "Father", "Sister", "Mother", "Cellarer", "Sacrist", "Almoner", "Infirmarer",
    "Cantor", "Kitchener", "Chapter", "King", "Queen", "Empress", "Prince",
    "Princess", "Duke", "Earl", "Countess", "Baron", "Lord", "Lady", "Knight",
    "Squire", "Sheriff", "Bailiff", "Reeve", "Steward", "Chancellor", "Herald",
    "Master Builder", "Master Mason", "Mason", "Stonemason", "Carpenter",
    "Blacksmith", "Miller", "Shepherd", "Merchant", "Outlaw", "Serf", "Peasant",
    "Jailer", "Gaoler", "Guard", "Mercenary", "Crusader", "Pilgrim", "Pope",
]

KNOWN_RELIGION_ARCH_TERMS: List[str] = [
    "Cathedral", "Priory", "Abbey", "Monastery", "Cloister", "Chapter House",
    "Scriptorium", "Infirmary", "Refectory", "Dormitory", "Chapel", "Church",
    "Sanctuary", "Altar", "Chancel", "Nave", "Transept", "Apse", "Crypt",
    "Vault", "Vaulting", "Buttress", "Flying Buttress", "Pillar", "Arch",
    "Pointed Arch", "Clerestory", "Belfry", "Steeple", "Spire", "Quarry",
    "Scaffold", "Scaffolding", "Mortar", "Limestone", "Freestone", "Rubble",
    "Mass", "Vespers", "Matins", "Lauds", "Prime", "Terce", "Sext", "None",
    "Compline", "Vigils", "Sermon", "Confession", "Penance", "Absolution",
    "Excommunication", "Blessing", "Relic", "Relics", "Shrine", "Pilgrimage",
    "Crusade", "Tithe", "Alms", "Vow", "Benedictine", "Rule of St. Benedict",
    "Gospel", "Scripture", "Psalms", "Bible", "Heresy", "Heretic", "Sin",
    "Purgatory", "Heaven", "Hell", "Charter", "Market Charter", "Toll",
    "Fleece", "Wool", "Shilling", "Penny", "Pence", "Pound", "Farthing",
    "Crown", "Throne", "Fief", "Treason", "Oath", "Homage", "Siege",
    "White Ship", "Anarchy",
]

STOPWORDS_CAP: Set[str] = {
    "I", "A", "An", "The", "And", "But", "Or", "Nor", "For", "Yet", "So",
    "If", "In", "On", "At", "To", "By", "Of", "As", "Up", "Is", "It", "We",
    "He", "She", "They", "You", "Me", "My", "His", "Her", "Our", "Your",
    "Their", "This", "That", "These", "Those", "Here", "There", "Where",
    "When", "What", "Which", "Who", "Whom", "Whose", "Why", "How", "All",
    "Any", "Some", "No", "Not", "Yes", "Oh", "Ah", "Well", "Now", "Then",
    "Just", "Only", "Very", "Too", "More", "Most", "Much", "Many", "Few",
    "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "First", "Second", "Third", "Last", "Next", "New", "Old", "Good",
    "Great", "Little", "Big", "Small", "Long", "Right", "Left", "Back",
    "Come", "Go", "Let", "Make", "Take", "Give", "Get", "See", "Look",
    "Know", "Think", "Tell", "Ask", "Say", "Said", "Do", "Does", "Did",
    "Have", "Has", "Had", "Be", "Been", "Being", "Am", "Are", "Was", "Were",
    "Will", "Would", "Shall", "Should", "Can", "Could", "May", "Might",
    "Must", "Don", "Didn", "Doesn", "Won", "Wouldn", "Can't", "Don't",
    "Wait", "Stop", "Help", "Please", "Thank", "Thanks", "Sorry", "Excuse",
    "Hello", "Goodbye", "Farewell", "Maybe", "Perhaps", "Never", "Always",
    "Still", "Even", "Also", "Again", "Once", "After", "Before", "Since",
    "Until", "While", "Because", "Though", "Although", "Unless", "Without",
    "With", "From", "Into", "Over", "Under", "About", "Between", "Through",
    "During", "Against", "Nothing", "Something", "Anything", "Everything",
    "Someone", "Anyone", "Everyone", "Nobody", "Enough", "Indeed", "True",
    "False", "Fine", "Sure", "Really", "Actually", "Course", "Of Course",
    "Look", "Listen", "Hold", "Keep", "Leave", "Stay", "Speak", "Quiet",
    "Careful", "Quick", "Hurry", "Move", "Open", "Close", "Save", "Load",
    "Options", "Settings", "Continue", "Back", "Quit", "Play", "Pause",
    "Chapter", "Book", "Prologue", "Epilogue", "Part", "Scene", "Map",
    "Controller", "Mouse", "Keyboard", "Steam", "Xbox", "PlayStation",
    "Space", "Esc", "Shift", "Ctrl", "Tab", "Enter",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "June", "July", "August",
    "September", "October", "November", "December",
    "Christmas", "Easter", "Lent", "Advent", "Pentecost", "Michaelmas",
    "Whitsun", "Midsummer",
}

TAG_STRIP_RE = re.compile(r"<[^>]+>|\{[^}]+\}")


def clean_sentence(s: str) -> str:
    s = TAG_STRIP_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_glossary() -> None:
    with open(DEDUP_MAP, "r", encoding="utf-8") as f:
        dedup_map = json.load(f)

    # Collect clean English sentences + speaker names from dedup_map
    sentences: List[str] = []
    speaker_tokens: Set[str] = set()
    for item in dedup_map.values():
        cleaned = clean_sentence(item["en"])
        if cleaned:
            sentences.append(cleaned)
        sp = item.get("speaker", "").strip()
        if sp and sp not in {"UI", "NPC", "Narrator", "Choice", "Thought", "Decision", "Object", "Item", "Clue/Note", "Location"}:
            if not sp.startswith("Choice ("):
                speaker_tokens.add(sp)
                for tok in sp.split():
                    if len(tok) >= 3 and tok[0].isupper():
                        speaker_tokens.add(tok)

    # 1. Exact/case-insensitive counting for curated lists (titles, religion/arch terms, known persons/places)
    # Use word-boundary matching
    results: Dict[str, Tuple[str, int, str]] = {}

    def is_better_example(cand: str, cur: str) -> bool:
        if not cur:
            return True
        c_words = len(cand.split())
        cur_words = len(cur.split())
        c_good = 4 <= c_words <= 22 and 25 <= len(cand) <= 130
        cur_good = 4 <= cur_words <= 22 and 25 <= len(cur) <= 130
        if c_good and not cur_good:
            return True
        if c_good and cur_good:
            return abs(len(cand) - 65) < abs(len(cur) - 65)
        if not c_good and not cur_good:
            return c_words > cur_words and len(cand) <= 140
        return False

    def record_term(term: str, kind: str, case_sensitive: bool = False) -> None:
        flags = 0 if case_sensitive else re.IGNORECASE
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])", flags)
        cnt = 0
        example = ""
        for sent in sentences:
            matches = pat.findall(sent)
            if matches:
                cnt += len(matches)
                cand = sent if len(sent) <= 140 else sent[:137] + "..."
                if is_better_example(cand, example):
                    example = cand
        if cnt >= 2:
            # Keep higher-priority category if already recorded
            if term not in results:
                results[term] = (kind, cnt, example)

    # Curated lists first
    for p in sorted(KNOWN_PERSONS):
        record_term(p, "인물", case_sensitive=True)
    for pl in sorted(KNOWN_PLACES):
        record_term(pl, "지명", case_sensitive=True)
    for t in KNOWN_TITLES:
        record_term(t, "직위/신분", case_sensitive=False)
    for term in KNOWN_RELIGION_ARCH_TERMS:
        record_term(term, "종교/건축/시대용어", case_sensitive=False)

    # Holidays / feast days (medieval calendar terms)
    for feast in ["Christmas", "Easter", "Lent", "Advent", "Pentecost", "Michaelmas", "Whitsun", "Midsummer"]:
        record_term(feast, "종교/건축/시대용어", case_sensitive=True)

    # 2. Statistical mining of mid-sentence capitalized proper nouns (1-3 words) not already captured
    # Mid-sentence = preceded by lowercase word, comma, or whitespace after a non-sentence-ending char
    mid_cap_re = re.compile(
        r"(?<=[a-z,;]\s)([A-Z][a-z']+(?:\s+(?:of|de|the|in|St\.)?\s*[A-Z][a-z']+){0,2})(?![A-Za-z])"
    )
    existing_lower = {k.lower() for k in results.keys()}
    mined_counts: Counter = Counter()
    mined_examples: Dict[str, str] = {}

    for sent in sentences:
        for m in mid_cap_re.finditer(sent):
            cand = m.group(1).strip(" '")
            # Strip trailing possessive 's
            if cand.endswith("'s"):
                cand = cand[:-2]
            if len(cand) < 3:
                continue
            if cand in STOPWORDS_CAP:
                continue
            if cand.lower() in existing_lower:
                continue
            # Filter out phrases where all words are stopwords
            words = [w for w in cand.split() if w not in {"of", "de", "the", "in"}]
            if not words or all(w in STOPWORDS_CAP for w in words):
                continue
            mined_counts[cand] += 1
            ex_cand = sent if len(sent) <= 140 else sent[:137] + "..."
            if cand not in mined_examples or is_better_example(ex_cand, mined_examples[cand]):
                mined_examples[cand] = ex_cand

    for cand, cnt in mined_counts.most_common():
        if cnt < 4:
            continue
        # Guess category from suffixes/prefixes or speaker list
        if cand in speaker_tokens or any(cand.startswith(pfx) for pfx in ("Prior ", "Bishop ", "King ", "Queen ", "Earl ", "Brother ", "Father ", "Sister ", "Lord ", "Lady ", "Sir ", "Saint ", "St. ")):
            kind = "인물"
        elif any(cand.endswith(sfx) for sfx in (" Castle", " Priory", " Cathedral", " Abbey", " Forest", " Gate", " Road", " Bridge", " Church", " Inn", " Tavern", " Wood", " Woods", " Village", " Shire", " River")):
            kind = "지명"
        else:
            kind = "고유명사(기타)"
        results[cand] = (kind, cnt, mined_examples[cand])

    # Sort by frequency descending, then alphabetically
    sorted_rows = sorted(results.items(), key=lambda kv: (-kv[1][1], kv[0].lower()))

    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["영어", "종류", "등장횟수", "예문"])
        for term, (kind, cnt, ex) in sorted_rows:
            writer.writerow([term, kind, cnt, ex])

    kind_counts = Counter(v[0] for v in results.values())
    print(f"=== 용어집 후보 추출 완료: 총 {len(sorted_rows)}개 ===")
    for k, v in kind_counts.most_common():
        print(f"  {k:<14}: {v:3d}개")
    print(f"저장 경로: {OUT_CSV}")
    print("\n상위 25개 미리보기:")
    for term, (kind, cnt, ex) in sorted_rows[:25]:
        print(f"  {cnt:4d} | {kind:<10} | {term:<22} | {ex[:55]}")


if __name__ == "__main__":
    extract_glossary()
