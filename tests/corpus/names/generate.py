#!/usr/bin/env python3
"""Generate the synthetic Malaysian names benchmark.

Deterministic and standard-library only. Run from the repository root:

    python tests/corpus/names/generate.py

Writes ``names.jsonl`` next to this file. Every value is invented from the
pools below (common Malaysian given names and surnames) and is not a record of
any real person. Templates are fixed, so the output is byte-stable.

Each line is ``{"id", "group", "text", "spans"}`` where ``spans`` holds
``{"entity_type", "start", "end"}`` with start inclusive and end exclusive, in
Python code points. ``PERSON`` is the only scored type.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "names.jsonl"

cases: list[dict] = []


def add(group: str, parts: list[str | tuple[str, str]]) -> None:
    """Assemble text from plain strings and (entity_type, literal) parts."""
    text = ""
    spans = []
    for part in parts:
        if isinstance(part, tuple):
            entity_type, literal = part
            start = len(text)
            spans.append({"entity_type": entity_type, "start": start, "end": start + len(literal)})
            text += literal
        else:
            text += part
    if any(c["group"] == group and c["text"] == text for c in cases):
        return
    number = sum(1 for c in cases if c["group"] == group) + 1
    cases.append({"id": f"{group}-{number:03d}", "group": group, "text": text, "spans": spans})


def P(name: str) -> tuple[str, str]:
    return ("PERSON", name)


# --------------------------------------------------------------------------- #
# Pools. Common Malaysian given names and surnames, compiled by hand.
# --------------------------------------------------------------------------- #
MALAY_GIVEN = [
    "Ahmad", "Aisyah", "Amir", "Anis", "Azman", "Farah", "Farid", "Hafiz", "Hasnah",
    "Izzat", "Kamil", "Khairul", "Liyna", "Mariam", "Nadia", "Nora", "Rashid",
    "Rizal", "Rozita", "Salmah", "Shahrul", "Syafiq", "Zainal", "Zulaikha",
]
MALAY_FATHER = [
    "Abu Bakar", "Abdul Rahman", "Ali", "Hassan", "Ibrahim", "Ismail", "Jaafar",
    "Kamal", "Mahmud", "Osman", "Rahim", "Salleh", "Yusof", "Zakaria",
]
MALAY_PREFIX = [
    "Muhammad", "Mohd", "Muhd", "Nur", "Nurul", "Siti", "Wan", "Nik", "Che",
    "Megat", "Puteri", "Awang", "Dayang",
]
MALAY_SINGLE = ["Faizal", "Hidayah", "Iskandar", "Jamal", "Kartini", "Latifah", "Roslan", "Suhaimi"]

CHINESE_SURNAME = [
    "Tan", "Lim", "Lee", "Wong", "Ng", "Chan", "Ong", "Teh", "Goh", "Chong",
    "Yap", "Low", "Khoo", "Cheah", "Ooi", "Liew", "Chin", "Foo", "Koh", "Lau",
    "Leong", "Yeoh", "Ho", "Chua", "Sim", "Tay", "Seah", "Pang",
]
CHINESE_GIVEN = [
    "Wei Ming", "Ah Kow", "Siew Lan", "Kok Wai", "Mei Ling", "Jun Hao", "Hui Min",
    "Chee Keong", "Bee Choo", "Wen Jie", "Sook Yee", "Kah Seng",
]
WESTERN_GIVEN = [
    "John", "Melissa", "Daniel", "Rachel", "Mark", "Cindy", "Aaron", "Sarah",
    "Nicholas", "Jasmine",
]

INDIAN_GIVEN = ["Kumar", "Priya", "Ravi", "Anitha", "Suresh", "Kavitha", "Vijay", "Deepa", "Arun", "Lakshmi"]
INDIAN_FATHER = ["Subramaniam", "Ramesh", "Muthu", "Raj", "Chandran", "Selvam", "Krishnan", "Perumal"]

EAST_GIVEN = ["Jimmy", "Mary", "Peter", "Lina", "Roland", "Susan"]
EAST_FATHER = ["Liang", "Jembu", "Umbat", "Saging", "Belayan", "Ranggau"]

MALAY_NAMES = [f"{given} bin {father}" for given in MALAY_GIVEN[:18] for father in MALAY_FATHER[:2]][:30]
MALAY_FEMALE = [f"{given} binti {father}" for given in MALAY_GIVEN[:15] for father in MALAY_FATHER[2:4]][:28]
CHINESE_NAMES = [f"{s} {g}" for s in CHINESE_SURNAME[:18] for g in CHINESE_GIVEN[:2]][:34]
WESTERN_CHINESE = [f"{w} {s}" for w in WESTERN_GIVEN for s in CHINESE_SURNAME[:3]][:30]

# --------------------------------------------------------------------------- #
# Positive groups
# --------------------------------------------------------------------------- #
PATRONYMIC_TEMPLATES = [
    "{n} called about the loan application yesterday.",
    "Please forward the file to {n} for review.",
    "Rekod pelanggan: {n}, cawangan Kuala Lumpur.",
    "The complaint was filed by {n} on Monday.",
    "{n} asked for a copy of the statement.",
]
for i, name in enumerate(MALAY_NAMES):
    add("malay-patronymic", [PATRONYMIC_TEMPLATES[i % len(PATRONYMIC_TEMPLATES)].format(n="__N__").split("__N__")[0], P(name),
                             PATRONYMIC_TEMPLATES[i % len(PATRONYMIC_TEMPLATES)].format(n="__N__").split("__N__")[1]])
# Variants of the connector.
for i, base in enumerate(MALAY_NAMES[18:24]):
    connector = ["binti", "bte", "bt.", "b."][i % 4]
    name = base.replace(" bin ", f" {connector} ")
    add("malay-patronymic", [f"Ahli baru: {''}", P(name), " telah mendaftar di kaunter."])

PREFIX_TAILS = ["bin Hassan", "binti Osman", "Hakim", "Aisyah", "Izzah", "Farhana bin Ali", "Zahra"]
for i, prefix in enumerate(MALAY_PREFIX):
    for tail in PREFIX_TAILS[i % 3:i % 3 + 2]:
        name = f"{prefix} {tail}"
        add("malay-prefix", ["Status permohonan ", P(name), " sedang diproses oleh jabatan."])

# Rank and respect honorifics sit outside the label (matching the seed corpus,
# where "Encik Ahmad bin Ali" labels "Ahmad bin Ali"). Royal prefixes are part of
# the name: "Tengku Zafrul" is one span.
RANKS = [
    "Datuk Seri", "Dato' Sri", "Tan Sri", "Puan Sri", "Toh Puan", "Tun", "Datuk",
    "Dato'", "Datin Paduka", "Datin", "Haji", "Hajah", "Dr", "Ir", "Ts", "Prof Dr",
    "Encik", "Puan", "Tuan", "Cik",
]
RANK_NAMES = [
    "Ahmad", "Zainab", "Muhyiddin", "Mahathir", "Khalid", "Rokiah", "Ismail", "Noraini",
    "Faizal", "Aziz", "Rahim", "Aisyah", "Priya", "Omar", "Seri Kamal",
]
ROYAL = ["Tengku", "Tunku", "Raja", "Syed", "Sharifah"]
ROYAL_NAMES = ["Zafrul", "Azizah", "Aminah", "Mokhzani", "Aishah", "Mahmud", "Puteri Zaleha", "Ibrahim"]
HONORIFIC_TEMPLATES = [
    "{prefix} will chair the briefing at 9am.",
    "The letter was signed by {prefix}.",
    "Sila hubungi {prefix} untuk pengesahan.",
    "According to {prefix}, the deadline moves to Friday.",
]


def rank_case(rank: str, name: str) -> None:
    for i in range(2):
        tmpl = HONORIFIC_TEMPLATES[i % len(HONORIFIC_TEMPLATES)]
        head, tail = tmpl.split("{prefix}")
        add("honorific", [head, rank + " ", P(name), tail])


def royal_case(prefix: str, given: str) -> None:
    name = f"{prefix} {given}"
    for i in range(2, 4):
        tmpl = HONORIFIC_TEMPLATES[i % len(HONORIFIC_TEMPLATES)]
        head, tail = tmpl.split("{prefix}")
        add("honorific", [head, P(name), tail])


for i, rank in enumerate(RANKS):
    rank_case(rank, RANK_NAMES[i % len(RANK_NAMES)])
    rank_case(rank, RANK_NAMES[(i + 5) % len(RANK_NAMES)])
for i, royal in enumerate(ROYAL):
    for given in ROYAL_NAMES[i % 3:i % 3 + 2]:
        royal_case(royal, given)
# Stacked ranks: every honorific stays outside the label.
for stack, given in (("Datuk Seri Dr", "Ahmad"), ("Tan Sri Datuk Seri", "Aziz"),
                     ("Dato' Sri Dr", "Wan Azizah"), ("Prof Dr", "Khalid")):
    for i in range(2):
        tmpl = HONORIFIC_TEMPLATES[i % len(HONORIFIC_TEMPLATES)]
        head, tail = tmpl.split("{prefix}")
        add("honorific", [head, stack + " ", P(given), tail])

for i, name in enumerate(CHINESE_NAMES):
    template = [
        "{n} paid the deposit in cash.",
        "Please cc {n} on the reply.",
        "Pelanggan {n} meminta salinan resit.",
        "The file was opened by {n} last week.",
    ][i % 4]
    head, tail = template.split("{n}")
    add("chinese", [head, P(name), tail])
for i, name in enumerate(WESTERN_CHINESE):
    add("chinese", [f"Received an enquiry from {''}", P(name), " about the new package."])
for i, name in enumerate(CHINESE_NAMES[10:18]):
    screaming = name.upper()
    add("chinese", ["SYSTEM NOTICE: ACCOUNT HOLDER ", P(screaming), " HAS UPDATED DETAILS."])

INDIAN_TEMPLATES = [
    "{n} submitted the claim on Friday.",
    "The shift supervisor is {n}.",
    "Pekerja {n} telah melaporkan kejadian itu.",
    "Complaint received from {n} by email.",
]
for i, given in enumerate(INDIAN_GIVEN):
    father = INDIAN_FATHER[i % len(INDIAN_FATHER)]
    connector = ["a/l", "a/p", "s/o", "d/o"][i % 4]
    name = f"{given} {connector} {father}"
    tmpl = INDIAN_TEMPLATES[i % len(INDIAN_TEMPLATES)]
    head, tail = tmpl.split("{n}")
    add("indian", [head, P(name), tail])
for i, given in enumerate(INDIAN_GIVEN):
    for j, connector in enumerate(("a/l", "a/p", "s/o", "d/o")):
        father = INDIAN_FATHER[(i + j) % len(INDIAN_FATHER)]
        name = f"{given} {connector} {father}"
        tmpl = INDIAN_TEMPLATES[(i + j) % len(INDIAN_TEMPLATES)]
        head, tail = tmpl.split("{n}")
        add("indian", [head, P(name), tail])
for i, given in enumerate(INDIAN_GIVEN[:10]):
    add("indian", ["Kepada: ", P(given), ", sila hadir ke kaunter sebelum jam 5 petang."])

EAST_TEMPLATES = [
    "Laporan diterima daripada {name} di pejabat daerah.",
    "{name} signed the tenancy agreement yesterday.",
    "Tuntutan tanah difailkan oleh {name}.",
    "Please contact {name} about the land survey.",
]
east_index = 0
for given in EAST_GIVEN:
    for father in EAST_FATHER:
        connector = "anak" if east_index % 2 == 0 else "ak"
        name = f"{given} {connector} {father}"
        tmpl = EAST_TEMPLATES[east_index % len(EAST_TEMPLATES)]
        head, tail = tmpl.split("{name}")
        add("east-malaysian", [head, P(name), tail])
        east_index += 1

GREETING_TEMPLATES = [
    "Hi {n}, could you send the slides before noon?",
    "Dear {n}, please find the invoice attached.",
    "Hai {n}, boleh tolong semak dokumen ini?",
    "Salam {n}, saya nak tanya pasal permohonan itu.",
    "Assalamualaikum {n}, ada masa esok?",
    "Hello {n}, the meeting moved to Thursday.",
    "Tuan {n}, surat anda telah kami terima.",
    "Puan {n}, sila kemas kini maklumat tersebut.",
    "Morning {n}, the report is ready for review.",
    "Selamat pagi {n}, mesyuarat bermula jam 10.",
    "To {n}: please confirm the transfer by 5pm.",
]
GREETING_NAMES = ["Aisyah", "Faizal", "Mei Ling", "Kumar", "Nadia", "Hafiz", "Rachel", "Suhaimi", "Priya", "Zulaikha",
                  "Iskandar", "Kavitha", "Daniel", "Farah", "Vijay", "Anis", "Siti Nurhaliza", "Lim Wei Ming",
                  "Ahmad Faizal", "Melissa Lim", "Tengku Zafrul", "Kumar a/l Subramaniam", "John Tan",
                  "Nur Izzah", "Mohd Hakim", "Kavitha a/p Selvam"]
for i, name in enumerate(GREETING_NAMES):
    for offset in (0, 8):
        tmpl = GREETING_TEMPLATES[(i + offset) % len(GREETING_TEMPLATES)]
        head, tail = tmpl.split("{n}")
        add("greeting", [head, P(name), tail])

LOWERCASE_TEMPLATES = [
    "tolong check dgn {n} dulu sebelum hantar",
    "hi {n} boleh tolong update spreadsheet tu",
    "email from {n} masuk semalam, belum reply",
    "ok {n} dah setel, tunggu approval je",
    "ask {n} pasal invoice tu, dia yg handle",
]
LOWERCASE_NAMES = ["ahmad", "aisyah", "faizal", "kumar", "mei ling", "nadia", "hafiz", "priya", "suhaimi", "zulaikha"]
for i, name in enumerate(LOWERCASE_NAMES):
    for offset in range(3):
        tmpl = LOWERCASE_TEMPLATES[(i + offset) % len(LOWERCASE_TEMPLATES)]
        head, tail = tmpl.split("{n}")
        add("lowercase", [head, P(name), tail])

ENGLISH_TEMPLATES = [
    "The applicant, {n}, submitted supporting documents on 3 March.",
    "I spoke to {n} in the finance team about the variance.",
    "Regards,\n{n}\nSenior Analyst",
    "{n} will cover the account while I am away.",
    "Please escalate this to {n} if the client calls again.",
]
ENGLISH_NAMES = [f"{g} {s}" for g in WESTERN_GIVEN for s in CHINESE_SURNAME[1:4]][:25]
for i, name in enumerate(ENGLISH_NAMES):
    tmpl = ENGLISH_TEMPLATES[i % len(ENGLISH_TEMPLATES)]
    head, tail = tmpl.split("{n}")
    add("english", [head, P(name), tail])

MALAY_TEMPLATES = [
    "Pemohon {n} telah mengemukakan dokumen sokongan semalam.",
    "Saya sudah berbincang dengan {n} dari bahagian kewangan.",
    "Yang benar,\n{n}\nEksekutif Akaun",
    "{n} akan menggantikan saya semasa cuti.",
    "Sila hubungi {n} jika pelanggan menelefon lagi.",
]
for i, name in enumerate((MALAY_NAMES + MALAY_FEMALE)[:30]):
    tmpl = MALAY_TEMPLATES[i % len(MALAY_TEMPLATES)]
    head, tail = tmpl.split("{n}")
    add("malay", [head, P(name), tail])

MANGLISH_TEMPLATES = [
    "already ask {n} to settle the payment, dia kata next week",
    "{n} said can deliver by Friday, so kita tunggu je",
    "that file ah, {n} yang handle, not me",
    "can you double check with {n} sebelum submit",
]
MANGLISH_NAMES = MALAY_NAMES[:8] + [f"Kumar a/l {INDIAN_FATHER[0]}", "Lim Wei Ming", f"Priya a/p {INDIAN_FATHER[1]}",
                                    "John Tan", "Siti Nurhaliza binti Tarudin", "Ahmad Faizal", "Tengku Zafrul",
                                    "Jimmy anak Liang", "Melissa Lim"]
MANGLISH_NAMES = MANGLISH_NAMES * 2
for i, name in enumerate(MANGLISH_NAMES):
    tmpl = MANGLISH_TEMPLATES[i % len(MANGLISH_TEMPLATES)]
    head, tail = tmpl.split("{n}")
    add("manglish", [head, P(name), tail])

# --------------------------------------------------------------------------- #
# Negative groups: nothing here is personal data.
# --------------------------------------------------------------------------- #
PLACES = [
    "Jalan Tun Razak", "Jalan Sultan Ismail", "Taman Tun Dr Ismail", "Jalan Dato' Onn",
    "Kompleks Siti Khadijah", "Wisma Tun Sambanthan", "Jalan Tengku Ampuan",
    "Taman Sri Petaling", "Persiaran Syed Putra", "Jalan Raja Chulan",
    "Bukit Tunku", "Taman Datuk Harun", "Jalan Haji Alias", "Kampung Tun Sardon",
    "Jalan Nik Omar", "Taman Megat", "Jalan Che Wan", "Lorong Syed Kechik",
    "Sekolah Kebangsaan Tunku Abdul Rahman", "Masjid Sultan Ismail",
    "Hospital Tengku Ampuan Rahimah", "Hentian Tun Razak", "Stadium Sultan Ibrahim",
    "Jambatan Tengku Mahkota", "Jalan Haji Taib", "Taman Tun Perak", "Pasar Besar Siti Khadijah",
    "Klinik Kesihatan Bandar Tun Razak", "Dewan Tun Abdul Razak", "Dataran Puteri Zaleha",
    "Jalan Syed Hussein", "Taman Raja Uda",
]
PLACE_TEMPLATES = [
    "Team lunch at {n} on Friday.",
    "The office is moving to {n} next month.",
    "Meeting point: {n}, ground floor.",
    "Jemputan ke program di {n} pada Isnin.",
    "Route 3 passes {n}.",
]
for i, place in enumerate(PLACES):
    tmpl = PLACE_TEMPLATES[i % len(PLACE_TEMPLATES)]
    add("negative-place", [tmpl.format(n=place)])

ORGS = [
    "Maybank", "Tenaga Nasional Berhad", "Lim & Tan Holdings", "Ahmad Zaki Resources",
    "Siti Khadijah Apparel", "Yusof Holdings", "Tan Chong Motor", "Ong & Low Advocates",
    "Haji Ismail Enterprise", "Syed Mohamed & Sons", "Nurul Enterprise", "Khairul Nizam Sdn Bhd",
    "Tengku Zafrul Institute", "Raja Ampat Shipping", "Wong Engineering Works",
    "Rahim & Co", "Che Wan Trading", "Halim Mazmin Berhad", "Ibrahim & Ismail Consulting",
    "Lee Rubber Holdings", "Teh Holdings Sdn Bhd", "Liew Engineering", "Rashidah Services",
    "Zainal Abidin & Associates", "Abu Bakar Motors", "Ng & Sons", "Ooi Trading",
    "Yusof Transport", "Priya Textiles",
]
ORG_TEMPLATES = [
    "We signed the contract with {n} last week.",
    "Invoice issued by {n} on 2 February.",
    "The tender was awarded to {n}.",
    "Pesanan dibuat melalui {n}.",
    "Shares of {n} rose two percent.",
]
for i, org in enumerate(ORGS):
    add("negative-org", [ORG_TEMPLATES[i % len(ORG_TEMPLATES)].format(n=org)])

COMMON_WORDS = [
    "the tan leather jacket", "lim x approaches zero in this proof", "ho ho ho said the warehouse clerk",
    "chan is short for channel in this config", "we tan hides at the plant",
    "low code platforms are popular", "yap about the score again", "the sim card expired",
    "sing a new song", "chin up, it is only Monday", "soy sauce and ho fun for lunch",
    "goh is the variable name in the legacy script", "che is a Catalan word here",
    "letter low means the lowest tier", "the form asks for sex and race",
    "note the tan delta in the graph", "buy teh tarik after the meeting",
    "the chan value is unset", "koh is an island in Thailand", "sim says the run will finish soon",
    "the low pass filter is enabled", "yap about it during standup", "chin up and carry on",
    "the ng directive in Angular is deprecated", "ho is a variable in the proof",
]
WORD_TEMPLATES = ["In this note, {n}.", "Context: {n}.", "Penerangan: {n}.", "{n}."]
for i, phrase in enumerate(COMMON_WORDS):
    add("negative-word", [WORD_TEMPLATES[i % len(WORD_TEMPLATES)].format(n=phrase)])

CODE_LINES = [
    "def test_malaysia_context(engine, text):",
    "class SitiConfig(BaseModel):",
    "ahmad_service = build_service()",
    "for ahmad_id in ahmad_ids:",
    "from tapisan.analyzer import AnalyzerEngine",
    "self.tan = tan",
    "lim = max(0, lim)",
    "assert result.faizal is None",
    "git log --author=raffieeey --oneline",
    "CREATE TABLE kumar_metrics (id INTEGER PRIMARY KEY)",
    "export MAYBANK_TAN_API_KEY=placeholder",
    "if name == 'AISYAH': return PERSON",
    "class TestSitiNurhaliza(unittest.TestCase):",
    "kohonen_map.train(kohonen_map.data)",
    "ahmad_ids = [row.id for row in rows]",
    "def faizal_handler(request):",
    "class LimWeiMingParser:",
    "SELECT * FROM siti_orders WHERE id = 1",
    "docker build -t kumar-api:latest .",
    "raise ValueError('tan is out of range')",
    "self.ho = ho",
    "import lim",
    "grep -r 'ahmad' src/",
]
CODE_TEMPLATES = [
    "{n}",
    "```python\n{n}\n```",
    "Run `{n}` before the build.",
    "$ {n}",
    "Line 42: {n}",
    "Traceback (most recent call last):\n  File \"app.py\", line 9, in <module>\n    {n}",
    "README example:\n\n    {n}",
]
for i, line in enumerate(CODE_LINES):
    for offset in (0, 5):
        add("negative-code", [CODE_TEMPLATES[(i + offset) % len(CODE_TEMPLATES)].format(n=line)])

# --------------------------------------------------------------------------- #
with OUTPUT.open("w", encoding="utf-8") as handle:
    for case in cases:
        handle.write(json.dumps(case, ensure_ascii=True, sort_keys=False) + "\n")

groups: dict[str, int] = {}
for case in cases:
    groups[case["group"]] = groups.get(case["group"], 0) + 1
print(f"wrote {len(cases)} cases to {OUTPUT}")
for group, count in sorted(groups.items()):
    print(f"  {group:20} {count}")
