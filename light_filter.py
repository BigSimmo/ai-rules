"""Light patient filter (Josh typed this rule, 1 Jan 2027, 10:55 pm Perth): hide ONLY labelled patient numbers, Medicare
numbers and passwords or keys, and let everything else through. It never refuses. Names, dates of birth, diagnoses,
doses and unlabelled codes pass unchanged. The Python twin of light-filter.mjs (light-cases.json tests both).
Not used for: public shared links, the clinical library's holds, email masking.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

NUMBER_HIDDEN = "[patient number hidden]"
MEDICARE_HIDDEN = "[Medicare number hidden]"
SECRET_HIDDEN = "[password hidden]"
MASK = {"number": NUMBER_HIDDEN, "medicare": MEDICARE_HIDDEN, "secret": SECRET_HIDDEN}
REASON = {"number": "labelled_patient_number", "medicare": "medicare_number", "secret": "secret"}
Span = tuple[int, int, str]

OWN_MASK_RE = re.compile(r"""\[(?:patient number|Medicare number|password) hidden\]""", re.ASCII)
LABEL = r"""(?:U\.?M\.?R\.?N|M\.?R\.?N|U\.?R\.?N|U\.?R\.?(?=[ .]*(?:no|num|number|id|#|:))|hosp(?:ital)?[ .]*(?:no|num|number|id)\b|medical[ ]+record(?:[ ]+(?:no|num|number|id))?|(?:patient|pt|chart)[ ]*(?:no|num|number|id)\b)"""
LINK = r"""(?:[ ]+(?:for|of)[ ]+[^\n\d:|]{1,40}?(?=[ ]+is\b|:))?(?:[\s:=#.,;"'()\[\]{}\/>-]|\b(?:is|was|no|num|number|id|code|of)\b){0,14}"""
_UNIT = r"""(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z])"""
# What ends a dose or a measurement, in full. Used only to leave an amount alone, never to hide more.
ANY_UNIT = r"""(?:mg|mcg|ug|ng|[\u00b5\u03bc]g|microg(?:rams?)?|micrograms?|nanog(?:rams?)?|milligrams?|grams?|kg|m?ls?|(?:milli|micro)?lit(?:re|er)s?|(?:milli|micro|nano|pico|[mnpu\u00b5\u03bc])?mol(?:es?)?|meq|i\.?u|ku|mu|u|g|(?:million|mega|international|int\.?)[ -]?(?:international[ ]?)?units?|mega|million|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|cells?|copies|x[ ]?10|bpm|mm[ ]?hg|cm|%)(?![A-Za-z])"""
GAP = r"""(?:[ ]{0,3}[(-]?|\t)(?!l(?![A-Za-z]))"""
AMT = r"""(?:\d{1,3}(?:(?:,|[ ]{1,3})\d{3})+|\d+)(?:\.\d+)?(?!\d)"""
BIG = r"""(?=\d(?:[ ,]{0,3}\d){4})""" + AMT
JOIN = r"""(?:[ ]{0,3}(?:-|/|&|\bto\b|\bup to\b|\bor\b|\band/or\b|\band\b|\bx\b)[ ]{0,3}|[ ]{0,3},?[ ]{0,3}\bthen\b[ ]{0,3})"""
# A patient number split in an unusual place ("UMRN 12 34567"), one digit at a time, or in thousands ("UMRN 1 234 567").
# Accepted only straight after a label or as the whole of a table cell, and never when it reads as an amount.
SPLIT = r"""(?:-|[ ]{1,3})"""
ODD = r"""(?:\d""" + SPLIT + r"""\d{6,7}|\d{2}""" + SPLIT + r"""\d{5,6}|\d{3}""" + SPLIT + r"""\d{5}|\d{3}[ ]{2,3}\d{4}|\d{4}[ ]{2,3}\d{3,4}|\d(?:""" + SPLIT + r"""\d){6}(?![ ,;-]{0,3}\d))(?<!000)(?!\d)"""
THOUSANDS = r"""\d{1,2}[ ]{1,3}\d{3}[ ]{1,3}(?!\d00)\d{3}(?!\d)"""
NOT_DOSE = r"""(?![.:]\d|[ ]?/[ ]?\d|(?:[ ]{1,3}(?:to|or)[ ]{1,3}\d[\d ,.]*)?[ -]{0,3}(?![lgu](?![A-Za-z]))(?:""" + ANY_UNIT + r"""|""" + _UNIT + r"""))"""
SPLITS = r"""(?:[A-Za-z][ -]{0,3}(?:\d{7}|""" + ODD + r""")(?!\d)""" + NOT_DOSE + r"""|""" + ODD + NOT_DOSE + r"""|""" + THOUSANDS + r"""(?![ ,;]{0,3}\d|[ ]{0,3}u(?![A-Za-z]))""" + NOT_DOSE + r""")(?![A-Za-z0-9]|-[0-9A-Fa-f]{4}-)"""
# A large round amount and its unit, singly or in a range: "1200000 to 2400000 units", "600 000 and/or 1 200 000 units".
ROUND_AHEAD_RE = re.compile(r"""(?:\d{1,3}(?:[ ]{1,3}\d{3})?[ ]{1,3}000|\d{3,}000|\d{3}00|\d{1,4}""" + JOIN + r"""\d{1,3}[ ]{1,3}000)(?!\d)(?:""" + JOIN + BIG + r""")*""" + GAP + ANY_UNIT, re.ASCII | re.I)
# After a comma or "and", a round amount is a dose even when the next amount is small ("1200000 then 600 units").
NEXT_DOSE_RE = re.compile(r"""(?:\d{3,}000|\d{3}00)(?!\d)(?:""" + JOIN + AMT + r"""|[ ]{0,3}[,;][ ]{0,3}""" + BIG + r""")+""" + GAP + ANY_UNIT, re.ASCII | re.I)
# A dose, a range or a list of doses: "75 micrograms/h", "50, 100, 150 mg".
FIGURES_RE = re.compile(AMT + r"""(?:(?:""" + JOIN + r"""|[ ]{0,3}[,;][ ]{0,3}(?:(?:and|or|then)[ ]{1,3})?)""" + AMT + r""")*[ ]{0,3}[-(]?""" + ANY_UNIT, re.ASCII | re.I)
NUMBER = r"""(?!\d{4}-\d\d-\d\d(?!\d))(?!0\d{3}[ -]\d{3}[ -]\d{3}(?!\d))(?!0\d[ -]\d{4}[ -]\d{4}(?!\d))(?:[A-Za-z][ -]?\d(?:[ -]?\d){6}|\d{5,10}|\d{2,4}[ -]\d{2,4}[ -]\d{2,4}(?!(?:[ ,]\d{3})*(?:\.\d+)?(?:[ ]?(?:-|to)[ ]?\d[\d.]*)?[ -]?(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z]))(?!\.\d|[ ]?/[ ]?\d)|\d{3,4}[ -]\d{3,4}(?!(?:\.\d+)?[ -]?(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z])))(?![A-Za-z0-9]|-[0-9A-Fa-f]{4}-)"""
# The amount and unit of a dose, tested where a number starts. One-letter units count only after a short number.
AMOUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
DOSE_UNIT = (r"(?:mg|mcg|ug|[\u00b5\u03bc]g|microg(?:rams?)?|micrograms?|milligrams?|grams?|kg|mls?|mmol|iu|international units?|units?|tabs?|"
             r"tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|%)(?![A-Za-z])")
# As in light-filter.mjs: seven digits in a row are a dose only in units or micrograms, and a range needs two long amounts.
LONG_UNIT = r"(?:mcg|ug|[\u00b5\u03bc]g|microg(?:rams?)?|micrograms?|iu|international units?|units?)(?![A-Za-z])"
DOSE_AT_RE = re.compile(
    rf"(?:{AMOUNT}[ -]?{LONG_UNIT}|(?!\d{{7}}){AMOUNT}[ -]?{DOSE_UNIT}"
    rf"|(?!\d{{7}})(?:(?!\d(?:[ ,]?\d){{4}}){AMOUNT}[ ]?(?:-|/|to)[ ]?|{AMOUNT}[ ]?(?:-|/|to)[ ]?(?=\d(?:[ ,]?\d){{4}})){AMOUNT}[ -]?{DOSE_UNIT}"
    rf"|(?!\d{{7}}){AMOUNT}[ ]?[glu](?![A-Za-z])(?!/(?!(?:h|hr|hour|min|day|kg|ml|l)(?![A-Za-z]))))", re.ASCII | re.I)
# A date with a four-digit year, or with a time after it, where the patient number was left blank.
DATE_RE = re.compile(r"(?:0?[1-9]|[12]\d|3[01])[ -](?:0?[1-9]|1[0-2])[ -](?:(?:19|20)\d\d(?!\d)|\d\d[ ,]{1,3}(?:[01]?\d|2[0-3]):[0-5]\d)", re.ASCII)


def _is_dose(text: str, at: int) -> bool:
    return bool(DOSE_AT_RE.match(text[at:at + 60]) or ROUND_AHEAD_RE.match(text[at:at + 80]) or DATE_RE.match(text[at:at + 80]))


# "MRN 738 334 50, 100, 150 mg": the third group is the first dose, so the number ends before it.
TWO_GROUPS_RE = re.compile(r"([0-9]{2,4}[ -][0-9]{2,4})[ ]+(?=[0-9]{2,4}\Z)")
# A third group that does not end in 0 or 5, before a comma or "and", is the number's own, not a dose list.
OWN_GROUP_RE = re.compile(r"[0-9]{3,4}[ ]{0,3}(?:[,;&]|-[ ]|and\b|or\b|then\b)", re.ASCII | re.I)


def _number_end(number: str, ahead: str) -> int:
    m = TWO_GROUPS_RE.match(number)
    if not m or m.end(1) <= 6:
        return len(number)
    rest = ahead[m.end():]
    if number[-1] not in "05" and OWN_GROUP_RE.match(rest):
        return len(number)
    return m.end(1) if FIGURES_RE.match(rest) else len(number)


SECRET_LABEL = r"""(?:password|passcode|passphrase|passwd|pwd|pin|secret|api[ _-]?key|secret[ _-]?key|access[ _-]?token|auth[ _-]?token|private[ _-]?key)"""
LABELLED_RE = re.compile(rf"(?<![A-Za-z0-9])(?:patient|client|pt)?{LABEL}s?(?![A-Za-z]){LINK}(?<![A-Za-z])({NUMBER})", re.ASCII | re.I)
SPLIT_LABELLED_RE = re.compile(rf"(?<![A-Za-z0-9])(?:patient|client|pt)?{LABEL}s?(?![A-Za-z]){LINK}(?<![A-Za-z])({SPLITS})", re.ASCII | re.I)
GLUED_RE = re.compile(r"""(?<![A-Za-z0-9])(?:U?MRN|URN)([A-Za-z]?\d{6,8})(?![A-Za-z0-9])""", re.ASCII | re.I)
MORE_RE = re.compile(rf"[ ]*(?:,|;|/|&|\band\b|\bor\b)[ ]*(?:and[ ]+)?(?=[A-Za-z]?\d{{6}})({NUMBER})", re.ASCII | re.I)
LABEL_AFTER_RE = re.compile(r"""(?<![A-Za-z0-9])([A-Za-z]?\d{6,8})(?=[ ]{0,2}[(\[]?[ ]?(?:U?MRN|URN)\b(?![ ]*[:=#]))""", re.ASCII | re.I)
LABEL_LINE_RE = re.compile(rf"(?<![A-Za-z0-9]){LABEL}s?(?![A-Za-z0-9])[^\n|]{{0,60}}\Z", re.ASCII | re.I)
CODE_RE = re.compile(r"""(?<![A-Za-z0-9])[A-Za-z]\d{7}(?![A-Za-z0-9]|-[0-9A-Fa-f]{4}-)""", re.ASCII)
COMMIT_WORD_RE = re.compile(r"""\b(?:commits?|sha|hash|build|branch|revision|rev|run|head)[ :#=]*\Z""", re.ASCII | re.I)
PATIENT_WORD_RE = re.compile(r"""(?<![A-Za-z0-9])(?:patients?|pts?|clients?)(?![A-Za-z0-9])[^\n]{0,60}\Z""", re.ASCII | re.I)
CLIENT_ONLY_RE = re.compile(r"""(?<![A-Za-z0-9])(?:patients?|pts?)(?![A-Za-z0-9])[^\n]{0,60}\Z""", re.ASCII | re.I)
MEDICARE_RE = re.compile(r"""\bmedicare\b[^\n]{0,60}?(?<!\d)([2-6]\d{3}[ .-]?\d{5}[ .-]?\d(?:[/-]?\d(?![\d.,]*\d|[ ]?[/-][ ]?\d|(?:[ ]\d{3})*[ -]?(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z])))?)(?!\d)""", re.ASCII | re.I)
COLUMNS = (
    ("number", re.compile(rf"^\W*{LABEL}s?\W*$|^\W*UR\W*$", re.ASCII | re.I),
     re.compile(rf"(?<![A-Za-z0-9])[A-Za-z]?\d{{5,10}}(?![A-Za-z0-9]|-[0-9A-Fa-f]{{4}}-)", re.ASCII | re.I)),
    ("medicare", re.compile(r"^\W*medicare(?:[ ]+(?:card|no|num|number))*\W*$", re.ASCII | re.I),
     re.compile(r"(?<!\d)[2-6]\d{3}[ .-]?\d{5}[ .-]?\d(?:[/-]?\d(?![\d.,]*\d|[ ]?[/-][ ]?\d|(?:[ ]\d{3})*[ -]?(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z])))?(?!\d)", re.ASCII | re.I)),
    ("secret", re.compile(rf"^\W*{SECRET_LABEL}s?\W*$", re.ASCII | re.I),
     re.compile(r"(?<!\S)(?=\S{0,200}\d)(?!\[)\S{4,200}(?!\S)", re.ASCII)),
    ("number", re.compile(rf"^\W*{LABEL}s?\W*$|^\W*UR\W*$", re.ASCII | re.I), re.compile(rf"\A[^A-Za-z0-9]*({SPLITS})(?=\W*\Z)", re.ASCII | re.I)),
)
SECRET_LINE_RE = re.compile(r"""(?<![A-Za-z0-9])""" + SECRET_LABEL + r"""(?:(?:[ ]+is)?[ ]*[:=]|[ ]+(?:for|to|of)[ ]+[^\n\d:=]{1,40}?[ ]is(?=[ ]+(?!\d+-?[A-Za-z]+\b)))[ ]*["']?((?=[^\s"']{0,200}\d)(?!https?:|op:|\$|%|\[|<|\{)[^\s"',;|]{6,200})""", re.ASCII | re.I)
KEY_NUMBER_RE = re.compile(r"""^(?:patient|client|pt|hospital)?[ _-]?(?:u?mrn|urn)s?(?:[ _-]?(?:no|num|number|id|value)s?)?$|^(?:hospital|medical[ _-]?record|patient|pt)[ _-]?(?:no|num|number|id)s?$""", re.ASCII | re.I)
KEY_MEDICARE_RE = re.compile(r"""^medicare(?:[ _-]?(?:no|num|number|card|card[ _-]?number))?$""", re.ASCII | re.I)
# A field named Medicare may also hold dots, or the card's last digit after a dot, slash or space.
MEDICARE_FIELD_RE = re.compile(r"""^\W*[2-6]\d{3}[ .-]?\d{5}[ .-]?\d(?:[ ./-]?\d)?\W*$""", re.ASCII)
ID_VALUE_RE = re.compile(r"""^(?!\s*\d{4}-\d\d-\d\d\s*$)\W*[A-Za-z]?(?:[ -]?\d){5,11}\W*$""", re.ASCII)
VALUE_KEY_RE = re.compile(r"""^(?:value|val|number|num|no|text|id)$""", re.ASCII | re.I)
LABEL_KEY_RE = re.compile(r"""^(?:label|name|key|field|type|heading|question)$""", re.ASCII | re.I)
PAIR_VALUE_RE = re.compile(r"""^(?:value|val|answer|text|content)$""", re.ASCII | re.I)
UUID_RE = re.compile(r"""^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$""", re.ASCII | re.I)
SECRET_KEY_HINT_RE = re.compile(r"""pass|pwd|pin|secret|token|key|auth|bearer|cred""", re.ASCII | re.I)
WORD_LIST_RE = re.compile(r"""^(?:labels|tags|keywords|topics|categories)$""", re.ASCII | re.I)
PAGE_TOKEN_RE = re.compile(r"""^(?:progress|next|page|next_?page|continuation|cursor|sync)[_-]?token$""", re.ASCII | re.I)
WORTH_RE = re.compile(r"""[\uFF10-\uFF19]|\d|pass|pwd|secret|token|key|bearer|\bpin\b|-----""", re.ASCII | re.I)
STATE_WORD_RE = re.compile(r"""^(?:required|optional|changed|unchanged|reset|expired|expires|missing|invalid|incorrect|correct|needed|unknown|none|null|undefined|true|false|hidden|set|unset|updated|rotated|stored|saved|pending|yes|no|v?\d+(?:\.\d+)+|\d{4}-\d\d-\d\d(?:T[\d:.]+Z?)?|[A-Z]{2,8}-\d{1,6})$""", re.ASCII | re.I)
SECRET_LEAD_RE = re.compile(r"""^(?:[A-Za-z0-9]+[ _-])*[A-Za-z]+\\?["']?[ \t*_`]*(?:[:=]|\bis\b)[ \t*_`]*\\?["']?(?=\S)""", re.ASCII | re.I)
END_LABEL_RE = re.compile(r'''(?:(?<![A-Za-z0-9])''' + LABEL + r'''s?|(?<![A-Za-z0-9])(?:medicare|''' + SECRET_LABEL + r'''))(?:[ ]+(?:no|num|number|card|is))*[\s:=#.*_"'-]*$''', re.ASCII | re.I)
SKIP_RE = re.compile(r"""</?[A-Za-z][^<>\n]{0,200}>|&(?:#\d{1,6}|#[xX][0-9A-Fa-f]{1,5}|[A-Za-z]{2,6});|[*`~\u200b-\u200f\u2060\ufeff\u00ad]+|_+|[\uff01-\uff5e]|[\u00a0\u2000-\u200a\u202f]|[\u2010-\u2015]""")
NAMED = {"nbsp": " ", "ensp": " ", "emsp": " ", "thinsp": " ", "colon": ":", "num": "#", "shy": "", "zwnj": "", "zwj": ""}
_UNIT = r"(?:mg|mcg|ug|microg(?:rams?)?|micrograms?|milligrams?|grams?|g|kg|ml|l|mmol|iu|u|units?|tabs?|tablets?|caps?|capsules?|puffs?|drops?|sprays?|patch(?:es)?|amps?|ampoules?|wafers?|vials?|lozenges?|sachets?|suppositor(?:y|ies)|pills?|doses?|times|x|hourly|hours?|hrs?|h|days?|daily|weeks?|weekly|months?|mane|nocte|bd|tds|qid|od|prn|%)(?![A-Za-z])"
_DOSE_NEXT = re.compile(rf"(?:\d{{1,3}}(?:[ ,]\d{{3}})*)?(?:\.\d+)?(?:[ ]?-[ ]?\d+(?:\.\d+)?)?[ -]?{_UNIT}", re.ASCII | re.I)
_LONG_NUMBER = re.compile(r"\d(?:[ -]?\d){5,}\Z", re.ASCII)
_LABEL_NEXT = re.compile(r"(?:U?MRN|URN|medicare|password)(?![a-z])", re.I)
_WORD = re.compile(r"[A-Za-z0-9]")
_TAIL = re.compile(r"""(?:\\?["'])?[.,;]?\Z""")
_WIDE = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}


def _plain_view(text: str) -> tuple[str, list[int]]:
    """The text as a person sees it, without its bold, code and web marks, and where each character was."""
    parts: list[str] = []
    places: list[int] = []
    start = 0
    for m in SKIP_RE.finditer(text):
        t, at = m.group(), m.start()
        parts.append(text[start:at])
        places.extend(range(start, at))
        start = m.end()
        code, shown = ord(t[0]), ""
        if (t[0] in "*`~_<" and text[start:start + 1] in tuple("0123456789.") and _LONG_NUMBER.search("".join(parts[-6:])[-14:])
                and _DOSE_NEXT.match(text[start:start + 30])):
            shown = " "  # "**MRN 7654321**2.5 mg": the mark ends the number, and the dose after it stays
        elif t[0] == "<":
            if re.match(r"<t[dh]\b", t, re.I):
                shown = "|"
            elif re.match(r"</tr\b", t, re.I):
                shown = "\n"
            elif re.match(r"</?(?:tr|p|div|li|br|table)\b", t, re.I):
                shown = " "
        elif t[0] == "&":
            body = t[1:-1]
            if body[0] == "#":
                n = int(body[2:], 16) if body[1] in "xX" else int(body[1:])
                shown = chr(n) if 31 < n < 0xFFFF else " "
            else:
                shown = NAMED.get(body.lower(), "&")
        elif t[0] == "_":
            shown = " " if at and _WORD.match(text[at - 1]) and _WORD.match(text[start:start + 1]) else ""
        elif t[0] in "*`~" and at and _WORD.match(text[at - 1]) and _LABEL_NEXT.match(text[start:start + 12]):
            shown = " "
        elif 0xFF01 <= code <= 0xFF5E:
            shown = chr(code - 0xFEE0)
        elif code == 0xA0 or 0x2000 <= code <= 0x200A or code == 0x202F:
            shown = " "
        elif 0x2010 <= code <= 0x2015:
            shown = "-"
        parts.append(shown)
        places.extend([at] * len(shown))
    parts.append(text[start:])
    places.extend(range(start, len(text)))
    return "".join(parts), places


def _table_spans(text: str) -> list[Span]:
    """Tables: a column under a label, or a label with its value in the next cell (bars, tabs and commas)."""
    spans: list[Span] = []
    for mark in "|\t,":
        if mark not in text:
            continue
        columns = None
        at = 0
        for line in text.split("\n"):
            start, at = at, at + len(line) + 1
            if mark not in line or len(line) > 20_000:
                columns = None
                continue
            cells, pos = [], 0
            for cell in line.split(mark):
                cells.append((cell, start + pos))
                pos += len(cell) + 1
            labelled = [(i, kind, value) for i, (cell, _) in enumerate(cells) if len(cell) <= 40
                        for kind, label, value in COLUMNS if label.search(cell)]
            for i, kind, value in [*(columns or []), *((i + 1, k, v) for i, k, v in labelled)]:
                if i < len(cells):
                    cell, where = cells[i]
                    spans += [(where + m.start(m.lastindex or 0), where + m.end(m.lastindex or 0), kind) for m in value.finditer(cell)
                              if kind == "medicare" or not _is_dose(cell, m.start(m.lastindex or 0))]
            columns = columns or labelled or None
    return spans


def _value_only(text: str, start: int, end: int) -> tuple[int, int]:
    piece = text[start:end]
    if piece.startswith("-----"):
        return start, end
    lead = SECRET_LEAD_RE.match(piece)
    first = start + (lead.end() if lead else 0)
    tail = _TAIL.search(piece)
    last = end - (len(tail.group()) if tail else 0)
    return (first, last) if last > first else (start, end)


def _plain_spans(original: str) -> list[Span]:
    seen, places = _plain_view(original)
    text = seen.translate(_WIDE)
    rows = text
    if re.search(r"<t[dhr]\b", original, re.I):
        rows = re.sub(r"\n", lambda m: " " if original[places[m.start()]] == "\n" else "\n", text)
    found = _table_spans(rows)
    found += [(*m.span(1), "medicare") for m in MEDICARE_RE.finditer(text)]
    starts = []
    for m in LABELLED_RE.finditer(text):
        start, end = m.span(1)
        found.append((start, start + _number_end(m.group(1), text[start:start + 120]), "number"))
        starts.append(end)
    for m in SPLIT_LABELLED_RE.finditer(text):
        found.append((*m.span(1), "number"))
        if not re.match(r"\W*(?:and|or)?\W*0", text[m.end(1):m.end(1) + 12], re.ASCII | re.I):
            starts.append(m.end(1))
    for start in starts:
        more = MORE_RE.match(text, start)
        while more and not NEXT_DOSE_RE.match(text[more.start(1):more.start(1) + 80]):
            found.append((*more.span(1), "number"))
            more = MORE_RE.match(text, more.end(1))
    for rx in (GLUED_RE, LABEL_AFTER_RE):
        found += [(*m.span(1), "number") for m in rx.finditer(text)]
    found += [(*m.span(1), "secret") for m in SECRET_LINE_RE.finditer(text)]
    for m in CODE_RE.finditer(text):
        before = text[max(0, m.start() - 90):m.start()]
        if COMMIT_WORD_RE.search(before):
            continue
        word = CLIENT_ONLY_RE if m.group()[0] in "abcdef" else PATIENT_WORD_RE
        if word.search(before) or LABEL_LINE_RE.search(before):
            found.append((*m.span(), "number"))
    return [(places[s], places[e - 1] + 1, kind) for s, e, kind in found if kind != "number" or not _is_dose(text, s)]


def _core() -> Callable[[str], dict]:
    """The secret and Medicare finder of the shared filter that sits beside this file."""
    global _find
    if _find is None:
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("_light_patient_filter", Path(__file__).with_name("patient_filter.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _find = module.find_core_spans
    return _find


_find: Callable[[str], dict] | None = None


def light_spans(text: str) -> list[Span]:
    """Where the three kinds sit: (start, end, kind), in order, never overlapping."""
    if not WORTH_RE.search(text):
        return []
    core = _core()(text)
    found: list[Span] = [(*_value_only(text, s, e), "secret") for s, e in core.get("secret", [])]
    found += _plain_spans(text)
    found = [sp for sp in found if sp[2] != "secret" or not STATE_WORD_RE.search(text[sp[0]:sp[1]])]
    # The shared finder can take the first digit of a dose that follows a Medicare number, so its hits are cut to the number.
    for s, e in core.get("medicare_number", []):
        if any(kind == "medicare" and a < e and s < b for a, b, kind in found):
            continue
        m = COLUMNS[1][2].search(text[s:e + 24])
        found.append((s + m.start(), min(e, s + m.end()), "medicare") if m and m.start() < e - s else (s, e, "medicare"))
    # A private key whose end is missing: everything from its first line on.
    key = text.rfind("-----BEGIN ")
    if key >= 0 and re.match(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----", text[key:key + 80]) and "-----END " not in text[key:]:
        found.append((key, len(text), "secret"))
    own = [m.span() for m in OWN_MASK_RE.finditer(text)]
    out: list[Span] = []
    for s, e, kind in sorted(found, key=lambda sp: (sp[0], -sp[1])):
        if e <= s or any(s < b and a < e for a, b in own):
            continue
        if out and s < out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e), out[-1][2])
        else:
            out.append((s, e, kind))
    return out


def cut(text: str, spans: list[Span]) -> str:
    parts, at = [], 0
    for s, e, kind in spans:
        parts += [text[at:s], MASK[kind]]
        at = e
    return "".join([*parts, text[at:]])


def _key_kind(key: str) -> str | None:
    return "number" if KEY_NUMBER_RE.search(key) else "medicare" if KEY_MEDICARE_RE.search(key) else None


def _as_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else None


def light_filter(value: Any, keep: Any = None) -> tuple[Any, list[str]]:
    """``(value with the three kinds hidden, kinds hidden)``. The same object comes back when nothing was hidden.
    ``keep(kind, text)`` returning true leaves that piece as it is."""
    hits: list[str] = []
    seen: dict[int, Any] = {}

    def hide(text: str, spans: list[Span]) -> str:
        spans = [sp for sp in spans if not (keep and keep(sp[2], text[sp[0]:sp[1]]))]
        hits.extend(sp[2] for sp in spans)
        return cut(text, spans)

    def clean(text: str, key: str) -> str:
        if not text or UUID_RE.search(text):
            return text
        if re.match(r"\s*[{\[]", text) and len(text) < 2_000_000 and WORTH_RE.search(text):
            count = len(hits)
            try:
                shown = walk(json.loads(text), key, 1)
                if len(hits) == count:
                    return text
                pretty = re.match(r"\s*[{\[]\s*\n", text)
                return json.dumps(shown, ensure_ascii=False, indent=2 if pretty else None, separators=None if pretty else (",", ":"))
            except (ValueError, RecursionError):
                del hits[count:]
        kind = _key_kind(key)
        if kind and (ID_VALUE_RE.search(text) or (kind == "medicare" and MEDICARE_FIELD_RE.search(text))):
            return hide(text, [(0, len(text), kind)])
        if spans := light_spans(text):
            return hide(text, spans)
        if SECRET_KEY_HINT_RE.search(key) and not PAGE_TOKEN_RE.search(key) and len(text) < 4096:
            named = light_spans(f"{key}={json.dumps(text, ensure_ascii=False)}")
            if any(sp[2] == "secret" and sp[1] > len(key) + 1 for sp in named):
                return hide(text, [(0, len(text), "secret")])
        return text

    def pair(before: Any, now: Any) -> list[Span] | None:
        text = _as_text(now)
        if (not isinstance(before, str) or len(before) > 60 or not text or len(text) > 200 or UUID_RE.search(text)
                or not END_LABEL_RE.search(before)):
            return None
        lead = re.sub(r"""[\s:=#.*_"'-]+\Z""", "", before) + ": "
        n = len(lead)
        return [(max(0, s - n), e - n, kind) for s, e, kind in light_spans(lead + text) if e > n] or None

    def split(a: Any, b: Any) -> tuple[Span, Span] | None:
        text = _as_text(b)
        if (not isinstance(a, str) or len(a) > 200 or not re.search(r"(?:[A-Za-z]|[0-9][ -]?)[0-9]\Z", a) or not text
                or not re.fullmatch(r"[0-9][0-9 -]{0,11}", text)):
            return None
        at = len(a)
        for gap in ("", " "):
            for s, e, kind in light_spans(a + gap + text):
                if kind != "secret" and s < at and e > at + len(gap):
                    if light_spans(a):
                        break
                    return (s, at, kind), (0, min(len(text), e - at - len(gap)), kind)
        return None

    def walk(item: Any, key: str = "", depth: int = 0) -> Any:
        listed = isinstance(item, (list, tuple))
        if not listed and not isinstance(item, dict):
            text = _as_text(item)
            if text is None:
                return item
            shown = clean(text, key)
            return item if shown == text else shown
        if depth > 200:
            return item
        if id(item) in seen:
            return seen[id(item)]
        out: Any = [] if listed else {}
        seen[id(item)] = out
        entries = list(enumerate(item)) if listed else list(item.items())
        label = None if listed else next((v for k, v in entries if isinstance(k, str) and LABEL_KEY_RE.search(k)
                                          and isinstance(v, str) and END_LABEL_RE.search(v)), None)
        ready: dict[int, str] = {}
        for i in range(len(entries) - 1):
            if parts := split(entries[i][1], entries[i + 1][1]):
                ready[i] = hide(entries[i][1], [parts[0]])
                ready[i + 1] = hide(_as_text(entries[i + 1][1]) or "", [parts[1]])
        for i, (k, v) in enumerate(entries):
            name = "" if listed else str(k)
            if i in ready:
                shown = ready[i]
            else:
                if listed:
                    spans = None if WORD_LIST_RE.search(key) or not i else pair(entries[i - 1][1], v)
                else:
                    spans = pair(label, v) if PAIR_VALUE_RE.search(name) else None
                inherit = listed or (_key_kind(key) and VALUE_KEY_RE.search(name))
                shown = hide(_as_text(v) or "", spans) if spans else walk(v, key if inherit else name, depth + 1)
            if listed:
                out.append(shown)
            else:
                found = light_spans(k) if isinstance(k, str) and len(k) > 7 else []
                out[hide(k, found) if found else k] = shown
        return out

    shown = walk(value)
    return (shown, hits) if hits else (value, [])


def light_text(text: Any) -> str:
    return light_filter(text if isinstance(text, str) else "" if text is None else str(text))[0]


def light_check(value: Any) -> dict[str, Any]:
    """For places that can only allow or refuse a call: blocked only for the three kinds."""
    _, hits = light_filter(value)
    return {"blocked": bool(hits), "tier": "light", "reasons": [REASON[k] for k in dict.fromkeys(hits)], "s1a_calibrated": True, "degraded": False}
