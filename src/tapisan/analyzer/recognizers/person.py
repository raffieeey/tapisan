"""Person-name recognisers for Malaysian text, without an NLP dependency.

The rules cover the name shapes an agent sees in Malaysian chat and documents:

* rank honorifics followed by a name (``Tan Sri``, ``Datuk Seri``, ``Dr``),
  including several stacked honorifics in a row, police and military ranks
  (``Inspektor``, ``Kapten``) and terms of address (``Cikgu``, ``Kak``);
* patronymic connectors without any honorific (``bin``, ``binti``, ``bt``,
  ``a/l``, ``a/p``, ``s/o``, ``d/o``, ``anak``, ``ak``), up to three words on
  each side;
* name prefixes that belong to the name itself (``Tengku``, ``Syed``, ``Wan``,
  ``Nur``, ``Mohd``), initials (``G. Ravi``) and Sikh names (``Karpal Singh``);
* Chinese surname-first names, Western given names with a surname, and Malay
  or Indian given names with a known father's name (``Noraini Abdullah``);
* names addressed directly (``Hi Aisyah``, ``Dear Lim Wei Ming``), signed under
  a valediction, written as a chat speaker or a role-labelled field
  (``Penerima: ...``), joined to another name, and lower-case chat names after
  a cue word (``dgn ahmad``);
* all-caps names on forms after a title, a prefix, or with known name words.

Two guards keep the rules honest. A name inside a capitalised phrase headed by
a place word (``Jalan``, ``Taman``, ``Kompleks``) or closed by a place noun
(``Road``, ``Park``) is part of a place name, and a name next to a company word
(``Sdn Bhd``, ``Holdings``, ``Enterprise``) is part of an organisation.
Neither is a person. Identifiers such as ``ahmad_service`` are skipped as well.

A third guard keeps source code out. A coding agent sends its own files through
the proxy, and a rewritten identifier breaks the code. No name is reported when
the text, or the fenced block that holds it, reads as source code, when its own
line looks like code (a call, an operator, a keyword at the start), or when it
sits inside backticks. The cost is that a real name hard-coded in a source file
is not reported as a person; identifiers next to it still are.

A capitalised run is a name only with corroboration: an honorific, a cue word,
a patronymic connector, a name prefix or a known given name or surname. Two
capitalised words alone (``Install Runtime``) are not enough, and neither is a
surname that is also an English word (``Low Priority``). A lower-case name
needs a cue word directly in front (``ask john smith``). Its first word must be
a known given name, or a Chinese surname followed by one (``cc tan wei ming``),
and each later word, up to three in all, must be a known given name or surname.
Without a cue, lower-case words are never a name.

Every span is the personal name only: honorifics stay outside, patronymic
connectors and name prefixes stay inside.

Known given names and surnames come from short seed lists and from bounded
cuts of the JPN name-popularity data; docs/NAMES.md records the source, rule,
cutoff and count of every vocabulary block.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable

from ...context import boost_for
from .base import FunctionRecognizer

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #
RANK_TITLES = (
    "Tan Sri", "Puan Sri", "Toh Puan", "Datuk Seri", "Datuk Wira", "Datuk Paduka",
    "Dato' Sri", "Dato' Seri", "Datin Paduka", "Prof Dr", "Dr Ir", "Datuk", "Dato'",
    # Sabah and Sarawak state titles (en.wikipedia "Malay styles and titles").
    "Datuk Seri Panglima", "Datuk Patinggi", "Datuk Amar", "Dato' Seri Utama", "Dato' Seri Diraja",
    "Datuk Sri",
    "Dato", "Datin", "Tun", "Haji", "Hajah", "Ustazah", "Ustaz", "Encik", "Puan",
    "Tuan", "Cik", "Prof", "Dr", "Ir", "Ts", "Mr", "Mrs", "Ms", "Miss", "Madam",
    "Sir", "En", "Pn",
    # Royal Malaysia Police ranks and their abbreviations (Pangkat PDRM table on
    # ms.wikipedia "Polis Diraja Malaysia"; English names from en.wikipedia
    # "Royal Malaysia Police", Police ranks).
    "Inspektor Jeneral", "Inspector General", "Konstabel", "Konst", "Lans Koperal", "L/Kpl",
    "Koperal", "Kpl", "Sarjan Mejar", "Sarjan", "Sjn", "Sub Inspektor", "Inspektor", "Insp",
    "ASP", "DSP", "Supt", "ACP", "SAC", "DCP", "Constable", "Lance Corporal", "L/Cpl", "Corporal",
    "Cpl", "Sergeant", "Sgt", "Inspector", "Superintendent",
    # Malaysian Armed Forces ranks (en.wikipedia "Malaysian Armed Forces ranks and
    # insignia"), without the English ranks that are everyday words (Major, General).
    "Leftenan Jeneral", "Mejar Jeneral", "Brigedier Jeneral", "Jeneral", "Leftenan Kolonel",
    "Kolonel", "Mejar", "Kapten", "Leftenan Muda", "Leftenan Komander", "Leftenan", "Laksamana Madya",
    "Laksamana Muda", "Laksamana Pertama", "Laksamana", "Kepten", "Komander", "Pegawai Waran",
    "Staf Sarjan", "Prebet", "Captain", "Capt", "Lt Col", "Lt", "Col",
    # Styles and short forms (en.wikipedia "Malay styles and titles": Yang
    # Berhormat, Yang Berbahagia, Hj., Hjh.), professions and terms of address
    # (en.wiktionary: cikgu, doktor, saudara, saudari, kak, kakak, pakcik, makcik).
    "Yang Amat Berhormat", "Yang Berhormat", "Yang Berbahagia", "YAB", "YB", "YBhg", "Hj", "Hjh",
    "Tn", "Mdm", "Profesor Madya", "Prof Madya", "Profesor", "Cikgu", "Doktor", "Saudara",
    "Saudari", "Sdr", "Sdri", "Kak", "Kakak", "Pakcik", "Makcik", "Uncle", "Aunty", "Auntie",
    # Compound Malay job titles, so the noun inside one is not read as a name
    # ("Cikgu Besar sedang bermesyuarat"), and clergy.
    "Guru Besar", "Cikgu Besar", "Doktor Pakar", "Ketua Kampung", "Penghulu", "Ketua Polis Daerah",
    "Ketua Polis Negeri", "Pastor", "Reverend", "Rev",
)
# Prefixes that are part of the name, not a rank, so they stay inside the span.
NAME_PREFIXES = (
    "Tengku", "Tunku", "Raja", "Syed", "Sharifah", "Wan", "Nik", "Che", "Megat",
    "Puteri", "Awang", "Dayang", "Muhammad", "Mohammad", "Mohd", "Muhd", "Nur",
    "Nurul", "Siti",
    # "Md." abbreviates Muhammad (en.wikipedia "Malay names"); "Abang" is a
    # Sarawak name element ("Abang Abdul Rahman Zohari Abang Openg",
    # en.wikipedia "Malay styles and titles").
    "Md", "Abang",
)
CONNECTORS = (
    "bin", "binti", "binte", "bte", "bt.", "bt", "b.", "a/l", "a/p", "s/o", "d/o", "anak", "ak",
)

PLACE_WORDS = (
    "jalan", "jln", "lebuh", "lebuhraya", "lorong", "persiaran", "taman", "kampung",
    "kg", "bukit", "seksyen", "kompleks", "wisma", "menara", "plaza", "masjid",
    "surau", "sekolah", "hospital", "klinik", "dewan", "stadium", "jambatan",
    "dataran", "pasar", "institut", "universiti", "maktab", "balai", "simpang",
    "mukim", "daerah", "stesen", "terminal", "pejabat", "hentian",
    "jabatan", "kementerian", "lembaga", "majlis", "bahagian", "agensi",
    "suruhanjaya", "unit", "seksyen",
    # Institutions and settlements that head a proper name. A place word only
    # suppresses a name inside the capitalised phrase it heads (see
    # _in_place_name), so an everyday "kolej" or "pusat" earlier in the
    # sentence leaves a later name alone.
    "kolej", "pusat", "politeknik", "sk", "smk", "sjk", "sjkc", "sjkt", "smjk", "kampong",
    "bandar", "pekan", "pulau", "sungai", "gunung", "tasik", "padang", "gereja", "kuil",
    "tokong", "pangsapuri", "kondominium", "felda", "lapangan",
    # The Malay word for each English place noun in PLACE_SUFFIXES that the
    # list above lacked, and the Klang Valley rail systems that head a station
    # name ("Monorel Raja Chulan", "LRT Dato' Keramat").
    "bangunan", "ladang", "hotel", "perpustakaan", "muzium", "kelab", "rumah", "istana", "pelabuhan",
    "jeti", "lrt", "mrt", "ktm", "monorel", "monorail", "brt", "erl",
)
# Malay words that head a business or an institution ("Kedai Kopi Ah Kow",
# "Restoran Rahman", "Yayasan Tunku Abdul Rahman", "Pos Laju"); they suppress
# a name inside the phrase they head, like PLACE_WORDS.
ORG_HEADS = frozenset({
    "kedai", "restoran", "warung", "gerai", "syarikat", "perniagaan", "butik", "yayasan", "persatuan",
    "pertubuhan", "koperasi", "pos",
})
# Street heads and rail systems that mark a place even in lower case ("kat
# jalan Tun Razak", "turun monorail Raja Chulan").
STREET_WORDS = frozenset({
    "jalan", "jln", "lorong", "lebuh", "lebuhraya", "persiaran", "taman", "kampung", "kg",
    "lrt", "mrt", "ktm", "monorel", "monorail", "brt", "erl", "stesen",
})
# English nouns that close a place named after a person ("Tunku Abdul Rahman Park").
PLACE_SUFFIXES = frozenset({
    "road", "street", "lane", "avenue", "park", "building", "tower", "hall", "mosque", "school",
    "hospital", "station", "bridge", "square", "garden", "gardens", "estate", "highway", "centre",
    "center", "hotel", "airport", "stadium", "library", "museum", "temple", "church", "town",
    # Nouns that close the name of a development, a facility or a landmark in
    # Malaysian English ("Kasturi Walk", "Puteri Harbour", "Tun Razak Exchange").
    "walk", "harbour", "harbor", "city", "exchange", "mall", "residence", "residences", "heights",
    "court", "villa", "villas", "point", "junction", "interchange", "sentral", "central", "club",
    "house", "palace", "market", "complex", "towers", "suites", "apartments", "campus", "village",
    "island", "beach", "hill", "hills", "lake", "valley", "bay", "port", "dock", "gate", "terminal",
})
# Forms of address never found inside a place name: a place phrase ends at them,
# so "Pusat Khidmat Encik Rahman" keeps the name.
_ADDRESS_TITLES = frozenset({"encik", "en", "puan", "pn", "cik", "mr", "mrs", "ms", "miss", "madam", "mdm", "sir"})
# Role heads that turn a following place word into part of a job title.
_PHRASE_STOPPERS = _ADDRESS_TITLES | {"ketua", "penghulu", "pengerusi", "pengarah"}
ORG_WORDS = (
    "sdn", "bhd", "berhad", "holdings", "holding", "enterprise", "trading",
    "motors", "motor", "engineering", "resources", "services", "textiles",
    "transport", "sons", "associates", "consulting", "consultants", "group",
    "corp", "corporation", "industries", "construction", "properties", "ventures",
    "technologies", "solutions", "academy", "college", "university", "bank",
    "insurance", "takaful", "foundation", "trust", "supplies", "marketing",
    "apparel", "garments", "enterprise", "shipping", "advocates", "institute",
    "institut", "sdn", "services", "solutions", "trading", "holdings",
    # Company-type nouns of courier, retail and food businesses ("Shopee
    # Express", "Lalamove Express", "Pos Ekspres").
    "express", "ekspres", "logistics", "courier", "cargo", "freight", "delivery", "mart", "store",
    "stores", "supermarket", "hypermarket", "pharmacy", "bakery", "catering", "travel", "tours",
)

# Capitalised words that are never a person's name in this context.
NOT_NAMES = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday january february march "
    "april may june july august september october november december today tomorrow "
    "yesterday morning afternoon evening night malaysia selangor johor penang sabah "
    "sarawak perak kedah kelantan pahang melaka negeri terengganu putrajaya labuan "
    "kuala lumpur shah alam johor bahru kota kinabalu kuching ipoh melaka "
    "dear hi hello salam regards thank thanks noted done okay ok yes no sir madam "
    "invoice report meeting deadline attachment email call reply regards"
    .split()
) | {
    # Groups and departments addressed in a salutation ("Dear Valued Customer",
    # "Hi Team"); a candidate is vetoed only when it is or ends with one.
    "team", "all", "everyone", "everybody", "guys", "semua", "customer", "customers", "department",
    "members", "committee", "colleagues", "parents", "students", "management", "service",
}

# Fixed phrases made of name words. A candidate that lies inside one is not a
# person; one that runs past it ("Cheng Beng Huat") is judged as usual.
NOT_NAME_PHRASES = frozenset({
    # place names
    "hong kong", "ho chi minh",
    # romanised Chinese (Mandarin, Cantonese, Hokkien) used in Malaysian English
    # and Malay: festivals and greetings
    "gong xi fa cai", "gong xi fatt choy", "gong xi fat choy", "kong hei fatt choy",
    "kung hei fat choy", "gong hei fat choy", "xin nian kuai le", "wan shi ru yi", "chap goh mei",
    "cap go meh", "cheng beng", "ching ming", "qing ming", "zhong qiu", "zhong qiu jie", "dong zhi",
    "chung yeung", "chong yang", "yee sang", "yu sheng", "lou sang", "lo hei", "yam seng", "ang pow",
    "ang pau", "hong bao", "hung bao",
    # practices and games
    "tai chi", "tai chi chuan", "qi gong", "chi kung", "feng shui", "kung fu", "wing chun", "mah jong",
    # dishes
    "bak kut teh", "char kway teow", "char kuey teow", "wan tan mee", "wantan mee", "chee cheong fun",
    "yong tau foo", "yong tau fu", "lo mai kai", "loh mai kai", "hokkien mee", "pan mee", "lor mee",
    "chai tow kway", "tau fu fah", "tau foo fah", "siew pau", "char siew", "char siu", "siu mai",
    "siew mai", "har gow", "dim sum", "yau char kwai", "you tiao", "bak kwa", "nian gao", "tang yuan",
    # Malay fixed compounds that open with a title or a surname
    "saudara mara", "sahabat handai", "prebet sapu", "teh tarik", "teh o", "teh ais", "teh halia",
})
_NOT_NAME_PHRASE = re.compile(
    r"(?<![\w])(?i:"
    + "|".join(r"[ \t-]+".join(map(re.escape, p.split())) for p in sorted(NOT_NAME_PHRASES, key=len, reverse=True))
    + r")(?![\w])"
)

CHINESE_SURNAMES = (
    "Tan", "Lim", "Lee", "Wong", "Ng", "Chan", "Ong", "Teh", "Goh", "Chong", "Yap",
    "Low", "Khoo", "Cheah", "Ooi", "Liew", "Chin", "Foo", "Koh", "Lau", "Leong",
    "Yeoh", "Ho", "Chua", "Sim", "Tay", "Seah", "Pang", "Neo", "Soh", "Quek",
)
# Surnames that are also English or Malay words ("Low Priority", "Sim Card",
# "Tong Sampah", "Yang Penting"); a name needs a known given name after them.
WORD_SURNAMES = frozenset({
    "low", "ho", "sim", "chin", "tan", "foo", "pang", "neo",
    "teh", "chew", "law", "saw", "go", "song", "tang", "sung", "ding", "ting", "tong", "lam",
    "moo", "boo", "yang", "mak", "hee", "wee", "yew", "chai", "loo", "hang", "yap", "bong", "chia",
    "ang", "koay", "boon", "see", "sum", "tai", "yam", "aw", "lo", "lye", "hon", "loh",
})
CHINESE_GIVEN = (
    "Wei", "Mei", "Ling", "Ah", "Siew", "Kok", "Jun", "Hui", "Chee", "Bee", "Wen",
    "Sook", "Kah", "Ming", "Lan", "Hao", "Min", "Yee", "Seng", "Choo", "Jie", "Kwan",
    "Hock", "Boon", "Chye", "Eng", "Fong", "Hock", "Kiat", "Lian", "Lai",
)
INDIAN_GIVEN = (
    "Kumar", "Priya", "Ravi", "Anitha", "Suresh", "Kavitha", "Vijay", "Deepa",
    "Arun", "Lakshmi", "Ramesh", "Muthu", "Raj", "Chandran", "Selvam", "Krishnan",
)
WESTERN_GIVEN = (
    "John", "Melissa", "Daniel", "Rachel", "Mark", "Cindy", "Aaron", "Sarah",
    "Nicholas", "Jasmine", "David", "Susan", "Peter", "Mary", "Michael", "Lisa",
    "Kevin", "Angela", "Brian", "Grace", "Eric", "Karen", "Jason", "Michelle",
)
MALAY_GIVEN_CAPS = (
    "Ahmad", "Aisyah", "Amir", "Anis", "Azman", "Farah", "Farid", "Hafiz", "Hasnah",
    "Izzat", "Kamil", "Khairul", "Mariam", "Nadia", "Nora", "Rashid", "Rizal",
    "Rozita", "Salmah", "Shahrul", "Syafiq", "Zainal", "Zulaikha", "Faizal",
    "Hidayah", "Iskandar", "Jamal", "Kartini", "Latifah", "Roslan", "Suhaimi",
)
INDIAN_GIVEN_NAMES = (
    "Aravind", "Arvind", "Logeswary", "Logeswari", "Suhaila", "Ravi", "Kavitha",
    "Priya", "Kumar", "Suresh", "Anitha", "Vijay", "Deepa", "Arun", "Lakshmi",
    "Ramesh", "Muthu", "Raj", "Chandran", "Selvam", "Krishnan", "Perumal",
    "Vignesh", "Vigneshwari", "Nadasan", "Subramaniam", "Rajesh", "Sangeetha",
)
MALAY_GIVEN = (
    "ahmad", "aisyah", "amir", "anis", "azman", "farah", "farid", "hafiz", "hasnah",
    "izzat", "kamil", "khairul", "mariam", "nadia", "nora", "rashid", "rizal",
    "rozita", "salmah", "shahrul", "syafiq", "zainal", "zulaikha", "faizal",
    "hidayah", "iskandar", "jamal", "kartini", "latifah", "roslan", "suhaimi",
    "nurul", "nur", "siti", "mohd", "muhammad", "wan", "nik",
)
# Surnames that close a lower-case Western name after a cue ("ask john smith").
WESTERN_SURNAMES = (
    "smith", "jones", "brown", "taylor", "wilson", "johnson", "williams", "davis",
    "miller", "anderson", "thomas", "jackson", "white", "harris", "martin",
    "thompson", "walker", "robinson", "clark", "lewis", "wright", "scott",
)
# Given names that are also everyday lower-case words ("ok mark it done",
# "dengan hidayah", "masalah dengan rahim", "untuk sara hidup", "bacaan
# yasin"); EVERYDAY_NAMES below are excluded in lower case as well.
_LOWER_AMBIGUOUS = frozenset({
    "mark", "grace", "nor", "ain", "putri", "hajar", "hidayah", "rahmah", "sai", "rahim", "sara",
    "yasin", "kasturi",
})

# --------------------------------------------------------------------------- #
# Sourced vocabulary. Each block below is derived from the JPN name-popularity
# data published on malaysiannames.com (data.gov.my, CC BY 4.0), fetched
# 2026-11-22 (UTC+8), by the rule stated above it, except where another public
# source is named. docs/NAMES.md records the source pages, rules, cutoffs and
# counts, and scripts/derive_vocab.py rebuilds every block from those pages
# (--check compares with this file); the lists above are the 1.4.4 seed lists.
# --------------------------------------------------------------------------- #
# Malay names: the 240 most common entries, split into words, name prefixes removed.
JPN_MALAY_GIVEN = (
    "Ahmad", "Adam", "Ammar", "Haziq", "Putri", "Nor", "Ainul", "Mardhiah", "Maryam", "Ismail",
    "Fatimah", "Azizah", "Noraini", "Rohani", "Firdaus", "Hasnah", "Zulkifli", "Norhayati",
    "Faridah", "Rosli", "Rohana", "Azman", "Abdullah", "Hamidah", "Aiman", "Roslan", "Azmi",
    "Zakaria", "Hafiz", "Zainab", "Rokiah", "Hajar", "Faizal", "Aishah", "Hidayah", "Ramli", "Afiq",
    "Ramlah", "Halimah", "Norliza", "Ibrahim", "Syafiq", "Syafiqah", "Zaiton", "Haikal", "Othman",
    "Irfan", "Jamilah", "Faiz", "Abu", "Bakar", "Zarina", "Rozita", "Salmah", "Azhar", "Suhaimi",
    "Zamri", "Roslina", "Asyraf", "Atiqah", "Izzati", "Abdul", "Rahman", "Athirah", "Nazri",
    "Azlina", "Anuar", "Ridzuan", "Fauzi", "Norhidayah", "Ain", "Mastura", "Juliana", "Fatihah",
    "Aisyah", "Aminah", "Rahmah", "Maimunah", "Hashim", "Mohamed", "Hassan", "Yusof", "Aziz",
    "Omar", "Ali", "Salleh", "Mat", "Hussein", "Amir", "Zainal", "Sulaiman", "Shah", "Hamid",
    "Mustafa", "Harun", "Jaafar", "Idris", "Daud", "Khairul", "Hamzah", "Rashid", "Halim", "Mahmud",
    "Osman", "Amin", "Ariffin", "Kamaruddin", "Yahya", "Hakim", "Rahim", "Sheikh", "Abidin",
    "Ishak", "Kassim", "Razak", "Sultan", "Zain", "Malik", "Nordin", "Ghazali", "Iskandar",
    "Razali", "Said", "Saiful", "Kadir", "Alif", "Isa", "Musa", "Ghani", "Khalid", "Nasir",
    "Shaari", "Arif", "Johari", "Yaakob", "Amirul", "Azlan", "Latif", "Samsudin", "Shamsul",
    "Farid", "Mokhtar", "Radzi", "Hussain", "Shafie", "Ayob", "Hisham", "Mansor", "Nizam", "Shukri",
    "Taib", "Abbas", "Akmal", "Chik", "Jamaluddin", "Zainuddin", "Azam", "Kamal", "Nadia", "Saad",
    "Fadzli", "Farah", "Hamdan", "Helmi", "Mazlan", "Reza", "Samad", "Shahrul", "Yasin", "Adnan",
    "Amar", "Danial", "Idrus", "Jamil", "Luqman", "Sabri", "Salim", "Sham", "Shan", "Yunus",
    "Bakri", "Din", "Kean", "Mamat", "Sani", "Sharif", "Sidek", "Sufian", "Talib", "Aminuddin",
    "Baharuddin", "Hanafi", "Hanif", "Jalil", "Ridhwan", "Wahab", "Alia", "Danish", "Fadzil", "Man",
    "Rahmat", "Rizal", "Sarah", "Shukor", "Azri", "Badrul", "Karim", "Khairuddin", "Nabila",
    "Nawawi", "Noh",
)
# Indian names: the 93 ranked entries before the site's unranked A-Z catalogue.
JPN_INDIAN_GIVEN = (
    "Sharvin", "Sai", "Darshan", "Harshini", "Janani", "Tharun", "Roshan", "Kavinesh", "Santhosh",
    "Haresh", "Harini", "Vaishnavi", "Saranya", "Sri", "Shalini", "Tharani", "Kirthana",
    "Subramaniam", "Saraswathy", "Saravanan", "Muniandy", "Ganesan", "Santhi", "Kavitha", "Suresh",
    "Letchumy", "Murugan", "Krishnan", "Saroja", "Muniamah", "Ramesh", "Arumugam", "Devi", "Dinesh",
    "Kalaivani", "Sumathi", "Kumaran", "Punitha", "Kasturi", "Kumar", "Prakash", "Amutha",
    "Pavitra", "Selvi", "Sivakumar", "Sharmila", "Balakrishnan", "Ramasamy", "Chandran", "Kesavan",
    "Rajendran", "Nanthini", "Vasanthi", "Ravi", "Vikneswaran", "Ravichandran", "Raman", "Vijaya",
    "Mohan", "Komathi", "Kamala", "Nirmala", "Vimala", "Mariayee", "Mahendran", "Munusamy",
    "Rajeswari", "Logeswaran", "Sangeetha", "Kumaresan", "Yogeswaran", "Darshini", "Susila",
    "Nagamah", "Pavithran", "Praveen", "Ramachandran", "Arvind", "Hariharan", "Maniam", "Navin",
    "Kamalam", "Perumal", "Supramaniam", "Letchimy", "Ramayee", "Keshvinder", "Rajan",
    "Reveentharan", "Tanasekharan", "Thirumurugan", "Yilamaran", "Parvati",
)
# Chinese given names: the syllables of the 120 most common two-syllable names.
JPN_CHINESE_SYLLABLES = (
    "Yu", "Xuan", "Yi", "Jia", "Zhi", "Xin", "Zi", "Chee", "Keong", "Ah", "Moi", "Kok", "Leong",
    "Seng", "Mei", "Ling", "Siew", "Lee", "Lan", "Hui", "Meng", "Chin", "Moy", "Eng", "Ai", "Sin",
    "Yee", "Kong", "Mooi", "Fong", "Wai", "Hong", "Kow", "Choo", "Poh", "Wei", "Peng", "Wen", "Jie",
    "Li", "Lian", "Yoke", "Wah", "Pei", "Ming", "Kim", "Kit", "Lek", "Loon", "Chong", "Swee",
    "Boon", "Fook", "Hua", "Kiow", "Kiu", "Loy", "Shak", "Siang", "Tiam", "Leng", "Aik", "Huang",
    "Mong", "Quan", "An", "Khang", "Ay", "Ban", "Bao", "Bei", "Bee", "Yin", "Beng", "Hee", "Huat",
    "Kiang", "Teong", "Bin", "Shen", "Bing", "Bo", "Boo", "Liat", "Chye", "Heong", "Bor", "Yang",
    "Cha", "Kee", "Chai", "Puan", "Thiam", "Chang", "Khim", "Yeow", "Chay", "Yan", "Chean", "Chung",
    "Ciang", "Heung", "Khoon", "Tean", "Chen", "Choon", "Cheng", "Guan", "Hau", "Hoe", "Teik",
    "Cheok", "Cher", "Puk", "Chew", "Peh", "Chi", "Wing", "Chia", "Zhen", "Chieng", "Hun",
)
# Western given names: every entry in the category (94).
JPN_WESTERN_GIVEN = (
    "Jayden", "Chloe", "Lucas", "Ethan", "Marcus", "Ryan", "Olivia", "Bryan", "Aiden", "Jason",
    "Isaac", "Kelvin", "Nicholas", "Daniel", "Alvin", "Vincent", "Michelle", "Ivan", "Nicole",
    "Darren", "Rachel", "Joey", "Eric", "Kevin", "Vivian", "Jonathan", "Michael", "Anthony",
    "Sophia", "Natasha", "Diana", "Eddie", "Mary", "Ann", "Maria", "Amelia", "Melissa", "Bella",
    "Danny", "Norman", "Samuel", "Sheila", "Gabriel", "Grace", "Harry", "Jean", "Myra", "Ronnie",
    "Sabrina", "Sasha", "Alan", "Anita", "Karen", "May", "Alina", "Elysa", "Emily", "Emma", "Heidi",
    "Adrianna", "Alicia", "Allen", "Anna", "Damian", "Damien", "Esther", "Flora", "Joan", "Nadine",
    "Samantha", "Serena", "Abel", "Aileen", "Alaina", "Ashley", "Dean", "Elizabeth", "Ellen",
    "Elsa", "Eva", "Helena", "Hetty", "Hollis", "June", "Ruby", "Russell", "Sheena", "Sonny",
    "Thalia", "Xander", "Kiara", "Joshua", "Marshall", "Gaspar",
)
# Chinese surnames: every entry in the category (156), without the particle "Ah".
JPN_CHINESE_SURNAMES = (
    "Tan", "Lee", "Lim", "Wong", "Chong", "Ng", "Chan", "Chin", "Yap", "Ong", "Goh", "Cheah",
    "Chew", "Gan", "Ooi", "Chua", "Fong", "Leong", "Low", "Teo", "Chen", "Choong", "Koh", "Lau",
    "Poh", "Sim", "Toh", "Wee", "Yeoh", "Yew", "Ang", "Chang", "Cheng", "Cheong", "Chia", "Foo",
    "Koo", "Law", "Ling", "Soh", "Teng", "Tiong", "Yeo", "Chor", "Eu", "Gooi", "Hee", "Huang",
    "Kok", "Moo", "Saw", "Siew", "Su", "Teoh", "Yang", "Yeap", "Yi", "Bong", "Boo", "Boon", "Chai",
    "Chaw", "Chiu", "Chooi", "Chun", "Chung", "Ding", "Ee", "Eoon", "Fook", "Fu", "Go", "Gwee",
    "Hang", "Hean", "Heng", "Hew", "Hiew", "Hon", "Hong", "Hoon", "Hsing", "Huan", "Kee", "Ko",
    "Koay", "Kuan", "Kwan", "Li", "Lian", "Lo", "Loh", "Loo", "Lwi", "Lye", "Mah", "Mak", "Neoh",
    "Nga", "Ngeh", "Ngwe", "Pang", "Phee", "Phoong", "Phua", "Poon", "Pua", "Seah", "See", "Seow",
    "Shi", "Shia", "Sie", "Siow", "Song", "Soo", "Soong", "Sum", "Sung", "Tai", "Tang", "Tham",
    "Tian", "Tiew", "Ting", "Tong", "Tsai", "Tung", "Wei", "Yan", "Yee", "Yeow", "Zhang", "Zhe",
    "Zhong", "Zheng", "Aw", "Baey", "Gho", "Jek", "Kuo", "Kuok", "Kwa", "Kwek", "Lam", "Lang",
    "Ngiam", "Phan", "Seet", "Shaw", "Tay", "Thum", "Xi", "Yam", "Yiu",
)
# The JPN category holds only 94 Western names and misses many common in
# Malaysia (Steven, Jessica, Andrew). Supplement: the top 100 male and top 100
# female names of the 1980s from the US Social Security Administration
# (ssa.gov/oact/babynames/decades/names1980s.html).
SSA_WESTERN_GIVEN = (
    "Michael", "Jessica", "Christopher", "Jennifer", "Matthew", "Amanda", "Joshua", "Ashley",
    "David", "Sarah", "James", "Stephanie", "Daniel", "Melissa", "Robert", "Nicole", "John",
    "Elizabeth", "Joseph", "Heather", "Jason", "Tiffany", "Justin", "Michelle", "Andrew", "Amber",
    "Ryan", "Megan", "William", "Amy", "Brian", "Rachel", "Brandon", "Kimberly", "Jonathan",
    "Christina", "Nicholas", "Lauren", "Anthony", "Crystal", "Eric", "Brittany", "Adam", "Rebecca",
    "Kevin", "Laura", "Thomas", "Danielle", "Steven", "Emily", "Timothy", "Samantha", "Richard",
    "Angela", "Jeremy", "Erin", "Jeffrey", "Kelly", "Kyle", "Sara", "Benjamin", "Lisa", "Aaron",
    "Katherine", "Charles", "Andrea", "Mark", "Jamie", "Jacob", "Mary", "Stephen", "Erica",
    "Patrick", "Courtney", "Scott", "Kristen", "Nathan", "Shannon", "Paul", "April", "Sean",
    "Katie", "Travis", "Lindsey", "Zachary", "Kristin", "Dustin", "Lindsay", "Gregory", "Christine",
    "Kenneth", "Alicia", "Jose", "Maria", "Tyler", "Vanessa", "Jesse", "Kathryn", "Alexander",
    "Allison", "Bryan", "Julie", "Samuel", "Anna", "Derek", "Tara", "Bradley", "Kayla", "Chad",
    "Natalie", "Shawn", "Victoria", "Edward", "Monica", "Jared", "Jacqueline", "Cody", "Holly",
    "Jordan", "Kristina", "Peter", "Patricia", "Corey", "Cassandra", "Keith", "Brandy", "Marcus",
    "Whitney", "Juan", "Chelsea", "Donald", "Brandi", "Ronald", "Catherine", "George", "Cynthia",
    "Phillip", "Kathleen", "Cory", "Veronica", "Joel", "Leslie", "Shane", "Natasha", "Douglas",
    "Krystal", "Antonio", "Stacy", "Carlos", "Diana", "Raymond", "Erika", "Brett", "Dana", "Gary",
    "Jenna", "Alex", "Meghan", "Nathaniel", "Carrie", "Craig", "Leah", "Ian", "Melanie", "Luis",
    "Brooke", "Derrick", "Karen", "Erik", "Alexandra", "Casey", "Valerie", "Philip", "Caitlin",
    "Frank", "Julia", "Evan", "Alyssa", "Gabriel", "Jasmine", "Victor", "Hannah", "Vincent",
    "Stacey", "Austin", "Brittney", "Brent", "Susan", "Larry", "Margaret", "Seth", "Sandra",
    "Wesley", "Candice", "Dennis", "Latoya", "Todd", "Bethany", "Christian", "Misty",
)
# Every romanised spelling in the site's dialect table of 14 surname characters.
DIALECT_SURNAMES = (
    "Tan", "Chan", "Chun", "Chin", "Tang", "Chen", "Ding", "Ting", "Teo", "Tiong", "Teoh", "Cheong",
    "Chong", "Zhang", "Ooi", "Wee", "Ng", "Wong", "Bong", "Huang", "Kok", "Koay", "Kwek", "Kuok",
    "Cheng", "Chung", "Choong", "Zhong", "Soh", "Saw", "Soo", "Su", "Tay", "Chang", "Zheng", "Teng",
    "Song", "Soong", "Sung", "Lim", "Lam", "Ling", "Tham", "Thum", "Tong", "Gooi", "Gwee", "Ngwe",
    "Wei", "Goh", "Go", "Gho",
)

# Sourced names that are also everyday English or Malay words, months or
# place-name elements ("Abu" is ash, "Shah Alam", "Grace Period", "May Day").
# They still count as evidence inside a name but never open one, and they are
# never read as a name in lower case.
EVERYDAY_NAMES = frozenset({
    "Abu", "Bakar", "Mat", "Shah", "Amin", "Sri", "Said", "Man", "Sham", "Sultan", "Hakim", "Arif",
    "Rahmat", "Grace", "May", "June", "Ruby", "Dean", "Jean", "Flora", "Mark", "Marshall", "Sonny",
    "Chad", "Jordan", "Austin", "Frank", "Christian", "Heather", "Amber", "Crystal", "April", "Holly",
    "Brandy", "Misty", "Victoria", "Chelsea", "Brooke", "Jasmine", "Dana",
})

# Pronouns and determiners, a closed class: a name never opens with one, so a
# title-case line such as "Kakak Saya Sakit" is not "Kak" plus a name.
FUNCTION_WORDS = frozenset({
    "saya", "aku", "kami", "kita", "anda", "awak", "kamu", "engkau", "dia", "ia", "beliau", "mereka",
    "ini", "itu", "i", "me", "my", "we", "our", "you", "your", "he", "him", "his", "she", "her", "it",
    "its", "they", "them", "their", "the", "this", "that", "these", "those",
    # prepositions and conjunctions, for title-case lines ("Thank You For Your Order")
    "for", "to", "of", "in", "on", "at", "by", "with", "from", "and", "or", "but", "because", "untuk",
    "atau", "dari", "daripada", "kepada", "pada", "ke", "oleh", "dengan", "kerana", "sebab", "atas",
})

# Capitalised words that are code, not a name: literals, types, keywords.
CODE_WORDS = frozenset(
    "true false none null nil self cls this void optional union string str int "
    "float bool boolean dict list tuple set any object type error exception "
    "return import class def lambda async await"
    .split()
)

# Cues that precede a name in a sentence or a chat message. Strong cues address
# the person directly, so any capitalized token after them may be a name. Generic
# cues are prepositions that also precede weekdays, places and objects, so a name
# after them must look like a name (gazetteer, name prefix or honorific).
STRONG_CUES = (
    "hi", "hai", "hello", "dear", "morning", "salam", "assalamualaikum",
    "selamat pagi", "selamat tengah hari", "selamat petang", "selamat malam",
    "cc", "ask", "hubungi", "dgn", "dengan", "daripada", "oleh", "kepada",
    "ok", "okay", "noted", "thanks", "tq", "terima kasih", "thank you", "sorry",
    # phrases that introduce a name in reports
    "dikenali sebagai", "known as", "bernama",
    # role nouns that precede a person's name in Malaysian case notes
    "klien", "client", "wakil", "pemohon", "applicant", "penjual", "pembeli",
    "pesakit", "patient", "pelanggan", "customer", "nama", "name", "pekerja",
    "staf", "staff", "tuan rumah",
)
GENERIC_CUES = (
    "to", "from", "contact", "email", "call", "tanya", "reply", "untuk", "utk", "at",
    "by", "with", "inform", "remind", "tell", "pm", "jumpa",
)
# Verbs that change a thing's language, platform, format or unit. Their "to"
# and "from" take that target, not a person ("port the code to Julia",
# "convert from Celsius to Kelvin", "migrated from Travis").
CONVERSION_VERBS = (
    "convert", "converts", "converted", "converting", "port", "ports", "ported", "porting",
    "rewrite", "rewrites", "rewrote", "rewritten", "rewriting", "transpile", "transpiles",
    "transpiled", "transpiling", "compile", "compiles", "compiled", "compiling", "migrate",
    "migrates", "migrated", "migrating", "upgrade", "upgrades", "upgraded", "upgrading", "downgrade",
    "downgrades", "downgraded", "downgrading", "switch", "switches", "switched", "switching",
)
# Verbs that follow a person in chat and reports ("Idris call tadi", "Rosli kata").
REPORTING_VERBS = (
    "kata", "cakap", "bagitau", "beritahu", "tanya", "minta", "suruh", "said", "says", "told",
    "asked", "called", "call", "replied", "wrote", "mentioned", "informed", "texted",
)

# Closing lines of a letter or an email; the next line, when it holds only a
# name, is the signature ("Regards,\nAniq Hamzah").
VALEDICTIONS = (
    "best regards", "kind regards", "warm regards", "warmest regards", "thanks and regards",
    "thanks & regards", "regards", "many thanks", "thanks", "thank you", "sincerely",
    "yours sincerely", "yours faithfully", "yours truly", "cheers", "terima kasih",
    "sekian, terima kasih", "sekian terima kasih", "salam hormat", "yang benar", "yang ikhlas",
    "wassalam",
)
# Departments and functions that sign for a team ("Regards,\nFinance Team"),
# and automated senders in a chat log ("[10:42] System: ..."). Four groups:
# the 1.4.5 seed; nouns for an organisational unit; the business functions a
# department or team is named after, in English and Malay; and the automated
# processes that sign a record or a message ("Updated by: Nightly Sync").
TEAM_WORDS = frozenset({
    "support", "desk", "office", "admin", "administration", "sales", "finance", "marketing",
    "accounts", "account", "operations", "procurement", "legal", "hr", "it", "secretariat",
    "urusetia", "pengurusan", "kewangan", "pentadbiran", "khidmat", "pelanggan", "system", "bot",
    # organisational units
    "team", "squad", "crew", "tribe", "chapter", "guild", "division", "section", "branch", "council",
    "panel", "board", "bureau", "pasukan", "kumpulan", "sektor", "cawangan", "jawatankuasa", "biro",
    # business functions
    "human", "people", "talent", "acquisition", "recruitment", "payroll", "billing", "collections",
    "credit", "control", "compliance", "audit", "risk", "security", "relations", "communications",
    "corporate", "strategy", "planning", "development", "research", "quality", "assurance",
    "logistics", "purchasing", "facilities", "maintenance", "training", "learning", "product",
    "platform", "infrastructure", "data", "analytics", "experience", "success", "care", "helpdesk",
    "treasury", "payable", "receivable", "partnerships", "outreach", "events", "design", "content",
    "devops", "backend", "frontend", "mobile", "growth", "sumber", "manusia", "perolehan", "kawalan",
    "kredit", "risiko", "keselamatan", "perhubungan", "komunikasi", "korporat", "perancangan",
    "pembangunan", "penyelidikan", "kualiti", "logistik", "pembelian", "fasiliti", "penyelenggaraan",
    "latihan", "teknologi", "maklumat", "aduan", "perkhidmatan", "ehwal", "kebajikan", "akademik",
    # automated processes
    "script", "job", "cron", "scheduler", "daemon", "pipeline", "sync", "import", "export", "backup",
    "monitor", "monitoring", "webhook", "worker", "automation", "integration", "migration", "noreply",
    "mailer", "robot", "autoresponder", "notifier",
    # services and infrastructure that speak in logs
    "server", "gateway", "payment", "build", "queue", "deployment",
    # runtime and infrastructure components that appear as the speaker in
    # system log lines
    "database", "redis", "postgres", "nginx", "apache", "docker", "kubernetes",
    "auth", "authentication", "authorization", "cache", "router", "proxy",
    "request", "response", "connection", "timeout", "retry", "session", "token",
    "endpoint", "message", "payload", "metrics", "health", "ready", "started",
    "failed", "result", "output", "input", "task", "process", "runtime",
    "compiler", "parser", "validator", "resolver", "storage", "filesystem",
    "network", "broker", "consumer", "producer", "listener", "container", "pod",
    "ingress", "egress", "cluster", "replica", "terraform", "python", "java",
    "node", "flask", "django", "chrome", "browser", "test", "assertion",
    "coverage", "package", "module", "component", "application", "app", "socket",
    "log", "event", "handler", "interceptor", "middleware", "transaction",
    "rollback", "checkpoint", "snapshot", "replication", "deadlock", "lock",
    "query", "upload", "download",
    # more runtime and product nouns that speak in system log lines
    "builder", "scanner", "transformer", "serializer", "deserializer", "executor",
    "registry", "repository", "publisher", "subscriber", "processor", "engine",
    "plugin", "adapter", "thread", "memory", "disk", "kernel", "telemetry",
    "logging", "logger", "tracing", "profiling", "incident", "failure", "settings",
    "mysql", "elasticsearch", "kafka", "rabbitmq", "mongodb", "github", "gitlab",
    "websocket", "http", "ssh", "tls", "dns", "dhcp", "sql", "vault", "secrets",
    "credentials", "react", "javascript", "typescript", "rust", "yarn",
    "pip", "ansible", "prometheus", "grafana", "sentry", "jenkins", "circleci",
    "datadog", "web", "api", "interface", "commit", "release", "testing",
    "benchmark", "review", "complete", "stopped", "restarted", "connected",
    "disconnected", "pending", "active", "inactive", "unknown", "default",
})
# Occupation and position nouns, English and Malay: what a person is called by
# their job ("Regards,\nPengurus Besar"), including the rank words that build a
# position title ("Senior", "Kanan", "Urusan" in "Pengarah Urusan"), the school
# subjects and duties a teacher is addressed by ("Cikgu Disiplin"), the
# workplaces a worker is named after ("Makcik Kantin"), and the delivery and
# ride-hailing services whose riders are addressed by the service ("Abang
# Grab"). After a form of address one of these names the role, not a person.
ROLE_NOUNS = frozenset({
    # positions and occupations, English
    "manager", "director", "officer", "executive", "administrator", "assistant", "secretary",
    "treasurer", "chairman", "chairperson", "chairwoman", "president", "chief", "head", "lead",
    "supervisor", "coordinator", "controller", "clerk", "receptionist", "cashier", "accountant",
    "auditor", "analyst", "engineer", "technician", "developer", "programmer", "designer",
    "consultant", "specialist", "advisor", "adviser", "counsellor", "counselor", "librarian",
    "principal", "headmaster", "headmistress", "teacher", "lecturer", "tutor", "instructor",
    "trainer", "coach", "nurse", "pharmacist", "dentist", "surgeon", "physician", "therapist",
    "warden", "guard", "watchman", "cleaner", "janitor", "gardener", "cook", "chef", "waiter",
    "waitress", "driver", "rider", "courier", "postman", "dispatcher", "despatch", "runner",
    "mechanic", "plumber", "electrician", "contractor", "operator", "minister", "speaker",
    "senator", "councillor", "mayor", "governor", "commissioner", "registrar", "bursar", "staff",
    "intern", "trainee", "volunteer", "representative", "agent", "storekeeper", "lorry", "lori",
    # positions and occupations, Malay
    "pengurus", "pengarah", "pegawai", "eksekutif", "pentadbir", "pembantu", "penolong",
    "setiausaha", "bendahari", "pengerusi", "presiden", "naib", "timbalan", "ketua", "penyelia",
    "penyelaras", "kerani", "juruwang", "akauntan", "juruaudit", "penganalisis", "jurutera",
    "juruteknik", "pereka", "perunding", "penasihat", "kaunselor", "pustakawan", "pengetua",
    "guru", "pensyarah", "jurulatih", "jururawat", "misi", "pengawal", "jaga", "tukang", "pencuci",
    "pemandu", "penghantar", "posmen", "mekanik", "kontraktor", "menteri", "pesuruhjaya",
    "pendaftar", "kakitangan", "pelatih", "sukarelawan", "ejen", "pemangku",
    # rank words inside a position title
    "senior", "junior", "general", "managing", "acting", "deputy", "vice", "regional", "besar",
    "kanan", "muda", "urusan", "tadbir",
    # school subjects of the KSSR and KSSM curricula, and teachers' duties
    "matematik", "sains", "sejarah", "geografi", "bahasa", "inggeris", "melayu", "agama", "moral",
    "pendidikan", "jasmani", "kimia", "fizik", "biologi", "ekonomi", "perakaunan", "muzik", "seni",
    "kelas", "disiplin", "kaunseling", "sukan", "asrama",
    # workplaces a worker is named after
    "kantin", "kafe", "cafe", "kafeteria", "cafeteria", "pantry", "dapur", "kaunter", "counter",
    "stor", "lobi", "lobby",
    # delivery and ride-hailing services in Malaysia
    "grab", "foodpanda", "lalamove", "shopeefood", "maxim", "indrive", "airasia",
})

# Malay common nouns that head a religious term ("Surah Yasin", "Solat Hajat",
# "Fardu Ain") or the name of an aid programme ("Tunai Rahmah", "Bantuan Sara
# Hidup"). A known name after one is part of the term, not a father's name.
TERM_HEADS = frozenset({
    "surah", "ayat", "juzuk", "kitab", "hadis", "solat", "sembahyang", "doa", "zikir", "wirid",
    "selawat", "tahlil", "bacaan", "fardu", "fardhu", "sunat", "sunnah", "wajib", "tunai",
    "bantuan", "sumbangan", "skim", "tabung", "biasiswa", "elaun", "insentif", "baucar", "geran",
    "pinjaman", "zakat", "asas",
})

# Words that label a log entry or a notice, not the person who wrote it
# ("[14:03] Critical Alert: ..."). Log severity levels: syslog (RFC 5424,
# section 6.2.1), Python logging, log4j and java.util.logging, with their usual
# short forms; and the English and Malay words that title a notice.
LOG_LABELS = frozenset({
    "emergency", "emerg", "alert", "critical", "crit", "error", "err", "warning", "warn", "notice",
    "informational", "info", "debug", "trace", "fatal", "severe", "config", "fine", "finer", "finest",
    "note", "reminder", "update", "announcement", "status", "summary", "nota", "notis", "peringatan",
    "makluman", "pengumuman", "amaran", "perhatian", "kemaskini", "notification",
})

# --------------------------------------------------------------------------- #
# Patterns. Name tokens are case sensitive; only the cue words ignore case.
# --------------------------------------------------------------------------- #
# A name word may carry an apostrophe or a hyphenated second part ("Nor'ain",
# "Ja'afar", "Wei-Ming"), but not a possessive "'s".
_TOKEN = r"[A-Z][a-z]{1,20}(?:['\u2019](?!s\b)[a-z]{1,20}|-[A-Z][a-z]{1,20})?"
_GAP = r"[ \t]+"
_PREFIX_WORD = "(?:" + "|".join(re.escape(p) for p in NAME_PREFIXES) + ")"
# Inside a name, a prefix may be abbreviated with a period ("Mohd. Faizal").
_NAME_TOKEN = rf"(?:{_PREFIX_WORD}\.|{_TOKEN})"
# Case-insensitive so "Suresh Kumar A/L Nadasan" is one name too, except the
# one-letter "b.": a capital "B." is an initial or a label ("Plan B. Review").
_CONNECTOR = r"(?:(?i:" + "|".join(re.escape(c) for c in CONNECTORS if c != "b.") + r")|b\.)"
# Up to three words on each side: "Siti Nur Aisyah binti Wan Ahmad Faizal".
_PATRONYMIC = rf"{_NAME_TOKEN}(?:{_GAP}{_NAME_TOKEN}){{0,2}}{_GAP}{_CONNECTOR}{_GAP}{_NAME_TOKEN}(?:{_GAP}{_NAME_TOKEN}){{0,2}}"
_NAME_BODY = rf"{_NAME_TOKEN}(?:{_GAP}{_NAME_TOKEN}){{0,2}}"
_TITLE = "(?:" + "|".join(
    r"\.?[ \t]+".join(re.escape(w) for w in t.split()) for t in sorted(RANK_TITLES, key=len, reverse=True)
) + ")"
# Honorifics between a cue and the name ("Hi Puan Zarina") stay outside the span.
_TITLES_BEFORE = rf"(?:{_TITLE}(?:[ \t.]+{_TITLE})*\.?[ \t]+)?"


def _alternation(words: Iterable[str]) -> str:
    """A regex matching any of ``words``, built as a character trie.

    Python's regex engine tries the branches of a flat alternation one by one,
    which is slow for hundreds of names; a trie shares prefixes. Optional
    endings are greedy, so the longest word still wins, as in a flat
    alternation sorted longest first.
    """
    trie: dict = {}
    for word in set(words):
        node = trie
        for char in word:
            node = node.setdefault(char, {})
        node[""] = {}

    def build(node: dict) -> str:
        branches = [re.escape(char) + build(child) for char, child in sorted(node.items()) if char]
        if not branches:
            return ""
        body = branches[0] if len(branches) == 1 else "(?:" + "|".join(branches) + ")"
        return f"(?:{body})?" if "" in node else body

    return "(?:" + build(trie) + ")"


# Seed and sourced lists merged. A sourced entry that is also a connector or a
# one-word honorific ("Bin", "Puan" among the Chinese syllables) is not a name.
_NOT_VOCABULARY = {c.capitalize() for c in CONNECTORS} | {t for t in RANK_TITLES if " " not in t}
_MALAY_NAMES = {*MALAY_GIVEN_CAPS, *JPN_MALAY_GIVEN} - _NOT_VOCABULARY
_INDIAN_NAMES = {*INDIAN_GIVEN, *INDIAN_GIVEN_NAMES, *JPN_INDIAN_GIVEN} - _NOT_VOCABULARY
_WESTERN_NAMES = {*WESTERN_GIVEN, *JPN_WESTERN_GIVEN, *SSA_WESTERN_GIVEN} - _NOT_VOCABULARY
_CHINESE_SYLLABLES = {*CHINESE_GIVEN, *JPN_CHINESE_SYLLABLES} - _NOT_VOCABULARY
_SURNAMES = {*CHINESE_SURNAMES, *JPN_CHINESE_SURNAMES, *DIALECT_SURNAMES} - _NOT_VOCABULARY
# Given names that may open a name on their own evidence.
_MALAY_OPENERS = _MALAY_NAMES - EVERYDAY_NAMES
_INDIAN_OPENERS = _INDIAN_NAMES - EVERYDAY_NAMES
_WESTERN_OPENERS = _WESTERN_NAMES - EVERYDAY_NAMES

_SURNAME = _alternation(_SURNAMES)
# A Western given name before a Chinese surname is corroborated by the surname,
# so the everyday ones count here ("Grace Lim").
_GIVEN = _alternation(_WESTERN_NAMES)
_GIVEN_ANY = _alternation({*_WESTERN_OPENERS, *_MALAY_OPENERS, *_INDIAN_OPENERS, *_CHINESE_SYLLABLES})
_STRONG_CUE = r"(?i:(?:" + "|".join(re.escape(c) for c in STRONG_CUES) + r"))"
_GENERIC_CUE = r"(?i:(?:" + "|".join(re.escape(c) for c in GENERIC_CUES) + r"))"
# A name that follows a generic preposition must start with something name-like.
_NAME_START = rf"(?:{_PREFIX_WORD}|{_GIVEN_ANY}|{_SURNAME}|{_TITLE})"

# 1. One or more stacked rank honorifics, then the name.
# Initials before a name, common in Malaysian Indian names ("G. Ravi", "M Kumar").
_INITIALS = r"(?:[A-Z]\.[ \t]*|[A-Z][ \t]+){1,3}"
_TITLE_RULE = re.compile(
    rf"(?<![\w]){_TITLE}(?:[ \t.]+{_TITLE})*\.?[ \t]+(?P<name>{_PATRONYMIC}|(?:{_INITIALS})?{_NAME_BODY})"
)
# 2. A patronymic with no honorific in front.
_PATRONYMIC_RULE = re.compile(rf"(?<![\w]){_PATRONYMIC}(?![\w])")
# 3. A name prefix that belongs to the name, with no honorific in front.
_PREFIX_RULE = re.compile(rf"(?<![\w]){_PREFIX_WORD}\.?{_GAP}(?:{_PATRONYMIC}|{_NAME_BODY})(?![\w])")
# 4. Chinese surname first, not a rank word such as "Tan Sri".
# A surname that opens a title ("Toh Puan", "Tan Sri") is not a name.
_CHINESE_RULE = re.compile(
    rf"(?<![\w]){_SURNAME}{_GAP}(?!(?:Sri|Seri|{_TITLE})\b){_TOKEN}(?:{_GAP}{_TOKEN})?(?![\w])"
)
# 3a. Initials with periods before a known name, no title: "S. Saravanan".
_INITIALS_RULE = re.compile(rf"(?<![\w.])(?:[A-Z]\.[ \t]?){{1,2}}(?P<name>{_TOKEN})(?:{_GAP}(?P<next>{_TOKEN}))?(?![\w])")
# 3a2. Sikh names: "Singh" and "Kaur" (en.wikipedia "Singh", "Kaur") close the
# given name and may take a family name after them ("Gobind Singh Deo").
_SIKH_RULE = re.compile(
    rf"(?<![\w])(?:(?P<lead>{_TOKEN}){_GAP})?(?P<given>{_TOKEN}){_GAP}(?P<marker>Singh|Kaur)"
    rf"(?:{_GAP}(?P<family>{_TOKEN}))?(?![\w])"
)
# 3b. Two Malay given names with no honorific: "Ahmad Faizal", "Nur Aisyah".
_MALAY_PAIR_RULE = re.compile(rf"(?<![\w]){_alternation(_MALAY_OPENERS)}{_GAP}(?P<second>{_TOKEN})(?![\w])")
# 3c. Indian given names written without a title: "Ravi Chandran", "Kavitha Ramanathan".
_INDIAN_RULE = re.compile(rf"(?<![\w]){_alternation(_INDIAN_OPENERS)}{_GAP}(?P<second>{_TOKEN})(?![\w])")
# 3d. A Western given name before a capitalised surname: "Jeffrey Lasimbang".
_WESTERN_PAIR_RULE = re.compile(rf"(?<![\w]){_alternation(_WESTERN_OPENERS)}{_GAP}(?P<second>{_TOKEN})(?![\w])")
# 4b. All-caps names: a patronymic connector, or a rank followed by a full-caps name.
_CAPS_PATRONYMIC_RULE = re.compile(
    r"(?<![\w])[A-Z][A-Z]+(?:[ \t]+[A-Z][A-Z]+){0,2}[ \t]+(?:BIN|BINTI|BINTE|BTE|BT\.?|B\.|A/L|A/P|S/O|D/O|ANAK|AK)[ \t]+[A-Z][A-Z]+(?:[ \t]+[A-Z][A-Z]+){0,2}(?![\w])"
)
# 5. Western given name followed by a Chinese surname.
_CAPS_SURNAME_RULE = re.compile(rf"(?<![\w]){_SURNAME.upper()}{_GAP}(?!SRI\b|SERI\b)[A-Z][A-Z]+(?:{_GAP}[A-Z][A-Z]+)?(?![\w])".replace("[A-Z][a-z]{1,20}", "[A-Z]+"))

# 6. Addressed directly: the cue sits outside the span.
_NAME_ALTERNATIVES = rf"{_PATRONYMIC}|{_PREFIX_WORD}{_GAP}(?:{_PATRONYMIC}|{_NAME_BODY})|{_GIVEN}{_GAP}{_SURNAME}|{_SURNAME}{_GAP}{_TOKEN}(?:{_GAP}{_TOKEN})?|{_NAME_BODY}"
_CUE_FOR_NAME = re.compile(
    rf"(?<![\w])(?P<cue>{_STRONG_CUE})\b(?P<sep>[\s,:]+){_TITLES_BEFORE}(?P<name>{_NAME_ALTERNATIVES})"
)
# "name:" and "nama:" are field labels; the label recogniser below owns them.
_LABEL_CUES = frozenset({"name", "nama"})
# After a generic preposition only a name-like token is accepted. A lone given
# name counts when punctuation closes it ("To Farah: please confirm").
# A lone given name also counts when it is a known opener and no capitalised
# word follows ("pm Zamri for the details").
_OPENER = _alternation({*_MALAY_OPENERS, *_INDIAN_OPENERS, *_WESTERN_OPENERS})
_CUE_GENERIC_NAME = re.compile(
    rf"(?<![\w]){_GENERIC_CUE}\b[\s,:]+{_TITLES_BEFORE}(?P<name>{_GIVEN_ANY}(?:{_GAP}{_TOKEN}){{1,2}}|{_GIVEN_ANY}(?=[ \t]*[:,])|{_OPENER}(?![\w])(?![ \t]+[A-Z])|{_PREFIX_WORD}{_GAP}(?:{_PATRONYMIC}|{_NAME_BODY})|{_SURNAME}{_GAP}{_TOKEN}(?:{_GAP}{_TOKEN})?)(?![\w])"
)
# 6b. Two capitalised words, corroborated by the gazetteer instead of a cue:
# two Chinese given names ("Wei Ling"), or any word before an Indian given name
# used as a father's name ("Ping Kumar").
_CHINESE_GIVEN_WORD = _alternation(_CHINESE_SYLLABLES)
# 5b. Western given name, Chinese surname, then an optional Chinese given name:
# "Jason Lim", "Damian Yan Kok Keong".
_GIVEN_SURNAME_RULE = re.compile(
    rf"(?<![\w]){_GIVEN}{_GAP}{_SURNAME}(?:{_GAP}{_CHINESE_GIVEN_WORD}(?:{_GAP}{_CHINESE_GIVEN_WORD})?)?(?![\w])"
)
_CHINESE_GIVEN_PAIR_RULE = re.compile(rf"(?<![\w]){_CHINESE_GIVEN_WORD}{_GAP}{_CHINESE_GIVEN_WORD}(?![\w])")
# The known name must close the run: in "Ahli Parlimen Nor Ashari" it opens
# the next pair instead.
_INDIAN_SECOND_RULE = re.compile(
    rf"(?<![\w])(?P<first>{_TOKEN}){_GAP}{_alternation(_INDIAN_OPENERS)}(?![\w])(?![ \t]+[A-Z])"
)
# The same shape with a Malay father's name: "Khatijah Azmi".
_MALAY_SECOND_RULE = re.compile(
    rf"(?<![\w])(?P<first>{_TOKEN}){_GAP}{_alternation(_MALAY_OPENERS - set(NAME_PREFIXES))}(?![\w])(?![ \t]+[A-Z])"
)
# 6b2. A known given name right before a reporting verb: "tadi Idris call".
_REPORTER_RULE = re.compile(
    rf"(?<![\w])(?P<name>{_OPENER})"
    rf"(?=[ \t]+(?:{'|'.join(REPORTING_VERBS)})\b)"
)
# 6c. A signature: a valediction line, then a line that holds only the name.
_VALEDICTION = r"(?i:" + "|".join(re.escape(v) for v in sorted(VALEDICTIONS, key=len, reverse=True)) + r")"
_SIGNATURE_RULE = re.compile(
    rf"(?m)^[ \t]*{_VALEDICTION}[ \t]*[,.!]?[ \t]*\n(?:[ \t]*\n)?[ \t]*(?:-+[ \t]*)?{_TITLES_BEFORE}"
    rf"(?P<name>{_PATRONYMIC}|{_TOKEN}(?:{_GAP}{_TOKEN}){{0,3}})[ \t]*,?[ \t]*$"
)
# 6d. A chat speaker at the start of a line: "[10:42] Hamidah: ...". A chat
# export stamps each message with a clock time, so a bracket counts as a stamp
# only when it holds one, and only date and time punctuation, an ISO "T" or a
# month name may sit around the clock: "[INFO]", "[db-01]", "[v1.02]" and
# "[build 12:34 completed]" open log lines. A quoted export can carry two
# stamps, and a quoted line keeps its ">" prefixes. After a stamp a speaker
# of two or three words counts, and so does a single Titlecase word that no
# veto list holds and that is not shaped like an English process noun, which
# log lines mint freely ("Builder:", "Syncing:") and names do not. An ALL-CAPS
# word ("WARN") and a lower-case word stay non-names, and without a stamp a
# single word must be a known name, because "Warning:", "Reminder:" and
# "Server:" share the speaker shape.
_CLOCK = r"\d{1,2}[:.]\d{2}"
_MONTHS = (
    "(?i:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?"
    "|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
    "|Januari|Februari|Mac|Mei|Julai|Ogos|Okt(?:ober)?|Dis(?:ember)?)"
)
_STAMP_TXT = rf"(?:[\d ,.:/\-\u00a0\u202f\u2013\u2014T]|{_MONTHS})"
_SPACES = r"[ \t\u00a0\u202f]*"
_GAPISH = r"[ \t\u00a0\u202f]+"
_STAMP_BRACKET = rf"\[{_STAMP_TXT}{{0,24}}?{_CLOCK}(?:{_SPACES}[AaPp]\.?[Mm]\.?)?{_STAMP_TXT}{{0,24}}\]"
_CHAT_SPEAKER_RULE = re.compile(
    rf"(?m)^[ \t]*(?:>{{1,3}}{_SPACES})*(?P<stamp>{_STAMP_BRACKET}{_SPACES}(?:{_STAMP_BRACKET}{_SPACES})?"
    rf"|\d{{1,2}}/\d{{1,2}}/\d{{2,4}},?{_GAPISH}{_CLOCK}(?:{_SPACES}[AaPp]\.?[Mm]\.?)?{_SPACES}[-\u2013\u2014]{_SPACES})?"
    rf"(?P<name>{_TOKEN}(?:{_GAP}{_TOKEN}){{0,2}}):{_GAPISH}\S"
)
# 6e. Another name joined to a found one: "Hi Vivian and Joshua", "A, B dan C".
_COORDINATED = re.compile(
    rf"(?:[ \t]*,[ \t]*(?:(?:and|dan)[ \t]+)?|[ \t]+(?:and|dan|&)[ \t]+){_TITLES_BEFORE}"
    rf"(?P<name>{_PATRONYMIC}|{_TOKEN}(?:{_GAP}{_TOKEN}){{0,2}})(?![\w])"
)
# 7. Lower-case chat name after the same strong cues. The name is a lookahead so
# a cue word that is not followed by a name ("email from ahmad") does not
# swallow the next cue. The gazetteer then decides how many words to keep.
# A form of address typed in lower case is a cue too ("kak siti", "encik ahmad").
LOWER_ADDRESS_CUES = (
    "encik", "en", "puan", "pn", "cik", "tuan", "kak", "kakak", "pakcik", "makcik", "uncle", "aunty",
    "auntie", "cikgu", "ustaz", "ustazah", "dr", "doktor", "datuk", "dato", "datin", "haji", "hj",
    "hajah", "hjh", "mr", "mrs", "ms", "miss", "madam", "mdm",
)
_LOWER_ADDRESS = r"(?i:" + "|".join(LOWER_ADDRESS_CUES) + r")\.?"
_CUE_FOR_LOWER = re.compile(
    rf"(?<![\w])(?:{_STRONG_CUE}|{_GENERIC_CUE}|{_LOWER_ADDRESS})(?:\b|(?<=\.))[\s,]+"
    rf"(?=(?P<name>[a-z]{{3,12}}(?:[ \t]+[a-z]{{2,12}}){{0,2}})(?![\w]))"
)
_LOWER_EXCLUDED = _LOWER_AMBIGUOUS | {w.lower() for w in EVERYDAY_NAMES}
# Given names that open a lower-case name on their own.
_LOWER_GIVEN = frozenset(
    {*MALAY_GIVEN, *(w.lower() for w in (*_MALAY_NAMES, *_INDIAN_NAMES, *_WESTERN_NAMES))} - _LOWER_EXCLUDED
)
# Chinese syllables count in lower case only in pairs ("mei ling"), since many
# are words on their own ("seng", "wing", "sin").
_LOWER_SYLLABLES = frozenset(w.lower() for w in _CHINESE_SYLLABLES) - _LOWER_EXCLUDED
_LOWER_GAZETTEER = _LOWER_GIVEN | _LOWER_SYLLABLES
_LOWER_CHINESE_SURNAMES = frozenset(s.lower() for s in _SURNAMES)
# Words that may close a lower-case name. A surname that is also a word
# ("go", "song") never extends one.
_LOWER_SURNAMES = frozenset(
    {*WESTERN_SURNAMES, *_LOWER_CHINESE_SURNAMES, *(n.lower() for n in _INDIAN_NAMES)} - WORD_SURNAMES
)
_CHINESE_NAME_WORDS = frozenset({*(g.lower() for g in _CHINESE_SYLLABLES), *_LOWER_CHINESE_SURNAMES})
_CUE_WORDS = frozenset({*STRONG_CUES, *GENERIC_CUES})
# Every known given name and surname, everyday ones included.
_PREFIX_WORDS = frozenset(p.lower() for p in NAME_PREFIXES)
_KNOWN_NAME_WORDS = frozenset(
    w.lower() for w in (*_MALAY_NAMES, *_INDIAN_NAMES, *_WESTERN_NAMES, *_CHINESE_SYLLABLES, *_SURNAMES)
)

_ID_CHARS = set("_@/\\")

# --------------------------------------------------------------------------- #
# Code context. A line is code when it carries a construct prose does not use:
# a keyword at the start, a call or an index glued to a word, a comparison or
# arrow operator, a template expression, or a CI workflow key.
# --------------------------------------------------------------------------- #
_CODE_LINE = re.compile(
    r"^[ \t]*(?:(?:def|class|import|return|raise|yield|elif|except|finally|lambda|async|await"
    r"|const|let|var|function|export|package|public|private|protected|static|fn|pub|impl)\b"
    r"|from[ \t]+[\w.]+[ \t]+import\b|@\w+)"
    r"|^[ \t]*(?:if|for|while|with|else|try)\b.*:[ \t]*$"
    r"|^[ \t]*(?:-[ \t]+)?(?:uses|run|runs-on|steps|jobs|needs|with|env|shell|strategy|matrix|permissions|on):"
    r"|^[ \t]+[a-z_][\w.-]*:[ \t]*$"
    r"|->|=>|==|!=|:=|\+=|&&|\|\||\$\{\{"
    r"|\w\(|\w\[|\{[ \t]*$|\)[ \t]*:[ \t]*$"
)
_FENCE = re.compile(r"^[ \t]*```[^\n]*\n.*?(?:^[ \t]*```[^\n]*$|\Z)", re.M | re.S)
# Share of non-blank lines that must be code before a whole block counts as source.
_CODE_SHARE = 0.25


def _mostly_code(block: str, minimum: int) -> bool:
    lines = [line for line in block.splitlines() if line.strip()]
    code = sum(1 for line in lines if _CODE_LINE.search(line))
    return code >= minimum and code >= _CODE_SHARE * len(lines)


def _code_ranges(text: str) -> list[tuple[int, int]]:
    """Ranges of ``text`` that read as source code: fenced blocks, or all of it."""
    ranges: list[tuple[int, int]] = []
    prose: list[str] = []
    last = 0
    for match in _FENCE.finditer(text):
        prose.append(text[last:match.start()])
        last = match.end()
        if _mostly_code(match.group(), minimum=1):
            ranges.append(match.span())
    prose.append(text[last:])
    # Chat around a pasted block stays prose; a source file outside any fence
    # needs several code lines before all of it counts as code.
    if _mostly_code("".join(prose), minimum=3):
        ranges.append((0, len(text)))
    return ranges


class _CodeContext:
    """Answers "is this span source code?" for one text.

    Everything is computed on first use and each line is judged once, so a long
    input with many candidates stays linear.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self._ranges: list[tuple[int, int]] | None = None
        self._line_starts: list[int] | None = None
        self._lines: dict[int, tuple[bool, list[tuple[int, int]]]] = {}

    def line_start(self, pos: int) -> int:
        if self._line_starts is None:
            self._line_starts = [0, *(m.end() for m in re.finditer("\n", self.text))]
        return self._line_starts[bisect_right(self._line_starts, pos) - 1]

    def _line(self, start: int) -> tuple[bool, list[tuple[int, int]]]:
        """Whether the line at ``start`` is code, and its `inline code` ranges."""
        if start not in self._lines:
            end = self.text.find("\n", start)
            line = self.text[start:len(self.text) if end < 0 else end]
            ticks = [m.start() + start for m in re.finditer(r"`+", line)]
            self._lines[start] = (bool(_CODE_LINE.search(line)), list(zip(ticks[::2], ticks[1::2])))
        return self._lines[start]

    def covers(self, start: int, end: int) -> bool:
        if self._ranges is None:
            self._ranges = _code_ranges(self.text)
        if any(low <= start and end <= high for low, high in self._ranges):
            return True
        is_code, inline = self._line(self.line_start(start))
        return is_code or any(low < start < high for low, high in inline)


def _sentence_start(text: str, start: int) -> bool:
    # A bounded look-back keeps long inputs linear.
    before = text[max(0, start - 80):start].rstrip(" \t")
    return not before or before[-1] in "\n.!?:;\"'`(*->"


_RUN_AFTER = re.compile(r"(?:[ \t]+[A-Z][\w']*)+")
# The last word of the capitalised run that continues a span.
_PHRASE_AFTER = re.compile(r"(?:[ \t]+[A-Z][\w']*)*[ \t]+([A-Z][a-z]+)(?![\w'])(?![ \t]+[A-Z])")
_RUN_WORD = re.compile(r"[A-Z][\w'\u2019/-]*\.?")


def _in_place_name(text: str, start: int, end: int) -> bool:
    """True when a place word heads the capitalised phrase that holds the span.

    Only the words joined to the span count: the capitalised run directly in
    front of it on the same line ("Hospital Sultanah Aminah", "Jalan Tun
    Razak"), a lower-case street word right before it, or a place noun right
    after it ("Anson Road"). A comma, a lower-case word or a form of address
    such as "Encik" ends the run, and a role head such as "Ketua" makes the run
    a role ("Ketua Kampung Zaini Rashid" is the village head, not a village).
    """
    before = text[max(0, start - 80):start]
    tokens = re.split(r"[ \t]+", before[before.rfind("\n") + 1:])
    # Walk back over the capitalised words joined to the span by spaces.
    run: list[str] = []
    i = len(tokens) - 2 if tokens and tokens[-1] == "" else -1
    while i >= 0 and _RUN_WORD.fullmatch(tokens[i]):
        run.append(tokens[i].lower())
        i -= 1
    words = [word for token in run for word in re.findall(r"[a-z']+", token)]
    if not any(word in _PHRASE_STOPPERS for word in words) and any(
        word in PLACE_WORDS or word in ORG_HEADS for word in words
    ):
        return True
    if i >= 0 and tokens[i] in STREET_WORDS:
        return True
    # The capitalised run that continues the span, closed by a place noun
    # ("Sultan Abdul Samad Building").
    following = _PHRASE_AFTER.match(text, end, min(len(text), end + 80))
    return bool(following and following.group(1).lower() in PLACE_SUFFIXES)


def _suppressed(text: str, start: int, end: int) -> bool:
    """True when the candidate is part of a place, an organisation or an identifier."""
    if start > 0 and text[start - 1] in _ID_CHARS:
        return True
    if end < len(text) and text[end] in _ID_CHARS:
        return True
    span = text[start:end]
    span_words = [w.lower() for w in re.findall(r"[A-Za-z]+", span)]
    if span_words and (span_words[0] in PLACE_WORDS or span_words[-1] in PLACE_SUFFIXES):
        return True
    if any(word in ORG_WORDS for word in span_words):
        return True
    if span in NOT_NAMES or span_words[-1:] and (span_words[-1] in NOT_NAMES or span_words[-1] in TEAM_WORDS):
        return True
    if _in_place_name(text, start, end):
        return True
    # "Lim & Tan", "Wong & Partners": a partner list is a firm unless a full
    # name follows the ampersand ("Allen Ang & Kelvin Phoong").
    partner = re.match(r"[ \t]*&[ \t]*((?:[A-Z][\w']*[ \t]*)+)", text[end:end + 80])
    if partner:
        partner_words = partner.group(1).lower().split()
        if len(partner_words) < 2 or any(word in ORG_WORDS for word in partner_words):
            return True
    # A company word right after the span, or later in the capitalised run that
    # continues it ("Hong Leong Islamic Bank").
    run_after = _RUN_AFTER.match(text, end, min(len(text), end + 80))
    if run_after and any(word.lower() in ORG_WORDS for word in run_after.group().split()):
        return True
    after = text[end:end + 60].lower().lstrip()
    after_words = re.findall(r"[a-z]+", after)
    return bool(after_words and after_words[0] in ORG_WORDS)


_ROLE_OR_TEAM = ROLE_NOUNS | TEAM_WORDS
# Words that make a field value, a signature or a chat speaker a team, a job,
# a company or a place rather than a person.
_NOT_A_PERSON_WORDS = (
    TEAM_WORDS, ROLE_NOUNS, NOT_NAMES, ORG_WORDS, ORG_HEADS, PLACE_WORDS, PLACE_SUFFIXES, LOG_LABELS,
)

# Every word of a title, except surnames ("Tan" in "Tan Sri") and place words
# ("Kampung" in "Ketua Kampung") inside one.
_TITLE_WORDS = {title.lower() for title in RANK_TITLES} | {
    word.lower() for title in RANK_TITLES for word in title.split()
    if word not in CHINESE_SURNAMES and word.lower() not in PLACE_WORDS
}


def _emit(text: str, start: int, end: int, score: float, reason: str, out: list, code: _CodeContext) -> None:
    raw = text[start:end].strip()
    if not raw or "_" in raw:
        return
    # A span made only of honorifics ("Prof Dr"), or of title, place, team and
    # job words ("Polis Daerah", "Payroll Unit"), is not a person, and neither
    # is one that opens with a job ("Menteri Wilayah"), even after a name
    # prefix ("Abang Grab").
    words = [word.strip(".,").lower() for word in raw.split()]
    if words and all(word in _TITLE_WORDS or word in PLACE_WORDS or word in _ROLE_OR_TEAM for word in words):
        return
    first = next((word for word in words if word not in _PREFIX_WORDS), "")
    if first in ROLE_NOUNS:
        return
    if any(word in CODE_WORDS for word in words) or words and words[0] in FUNCTION_WORDS:
        return
    if _suppressed(text, start, end) or code.covers(start, end):
        return
    out.append((start, end, score, {"reason": reason}))


def _trusted_first_word(text: str, start: int, word: str) -> bool:
    """True when an unlisted capitalised word may open a name ("Ping Kumar")."""
    lower = word.lower()
    if lower in _TITLE_WORDS or lower in _CUE_WORDS or lower in NOT_NAMES or lower in CODE_WORDS:
        return False
    if lower in PLACE_WORDS or lower in ORG_WORDS:
        return False
    # Every sentence opens with a capital, so a sentence's first word is no evidence.
    return not _sentence_start(text, start)


_RANGE_START = r"(?i:\b(?:from|dari|daripada))[ \t]+"
_RANGE_END = r"[ \t]+(?i:to|ke|kepada)[ \t]+"
_RANGE_WORD = r"([A-Z][\w-]*)"
_RANGE_BEFORE_FROM = re.compile(rf"{_RANGE_START}$")
_RANGE_AFTER_FROM = re.compile(rf"{_RANGE_END}{_RANGE_WORD}")
_RANGE_BEFORE_TO = re.compile(rf"{_RANGE_START}{_RANGE_WORD}{_RANGE_END}$")
_CONVERSION = re.compile(r"(?i:\b(?:" + "|".join(CONVERSION_VERBS) + r")\b)")


def _names_a_thing(text: str, start: int, end: int) -> bool:
    """True when a lone word after "to" or "from" is a target, not a person.

    "from A to B" joins two things of one kind, so when the other end is a
    capitalised word that is not a known name ("from Travis to GitHub", "from
    Celsius to Kelvin"), neither end is a person. A verb that converts a thing
    in the same clause ("port the code to Julia") makes the word the target
    format.
    """
    before = text[max(0, start - 80):start]
    counterpart = None
    if _RANGE_BEFORE_FROM.search(before):
        after = _RANGE_AFTER_FROM.match(text, end, min(len(text), end + 60))
        counterpart = after and after.group(1)
    else:
        prior = _RANGE_BEFORE_TO.search(before)
        counterpart = prior and prior.group(1)
    if counterpart and counterpart.lower() not in _KNOWN_NAME_WORDS:
        return True
    clause = re.split(r"[.!?;:\n]", before)[-1]
    return bool(_CONVERSION.search(clause))


_WORD_BEFORE = re.compile(r"([A-Z][\w'\u2019/-]*)\.?[ \t]+$")


def _opens_run(text: str, start: int) -> bool:
    """True when no capitalised word is joined to the span from the left.

    A title, cue, role label, job or function word may stand there ("Pelajar
    Syafiqah Ismail", "Saya Khatijah Azmi"); any other capitalised word makes
    the span the tail of a longer proper noun ("Bantuan Tunai Rahmah",
    "Monorail Sultan Ismail").
    """
    before = _WORD_BEFORE.search(text, max(0, start - 40), start)
    if not before:
        return True
    word = before.group(1).lower()
    return any(word in words for words in (_TITLE_WORDS, _CUE_WORDS, _ROLE_LABEL_WORDS, ROLE_NOUNS, FUNCTION_WORDS))


def _father_name_ok(text: str, start: int, first: str) -> bool:
    """An unlisted word before a known father's name ("Khatijah Azmi") must
    open its run and must not head a religious or programme term."""
    return (
        _trusted_first_word(text, start, first)
        and first.lower() not in TERM_HEADS
        and _opens_run(text, start)
    )


def _surname_corroborated(run: str) -> bool:
    """A surname that is also an English word needs a known name after it."""
    words = run.lower().split()
    return words[0] not in WORD_SURNAMES or any(word in _CHINESE_NAME_WORDS for word in words[1:])


def _speaker_ok(name: str, stamped: bool) -> bool:
    words = [word.lower() for word in name.split()]
    known = words[0] in _KNOWN_NAME_WORDS and name.split()[0] not in EVERYDAY_NAMES
    if len(words) == 1 and known:
        return True
    vetoes = (*_NOT_A_PERSON_WORDS, FUNCTION_WORDS, CODE_WORDS, _TITLE_WORDS, _CUE_WORDS)
    if any(word in veto for word in words for veto in vetoes):
        return False
    if not _cue_name_ok(name):
        return False
    if known or len(words) > 1:
        return known or stamped
    # A one-word speaker with no name evidence is the ambiguous shape: a
    # Titlecase word that no veto list holds still counts after a stamp, but
    # not when it is shaped like an English process noun, which log lines
    # mint freely ("Builder:", "Syncing:") and a name does not. An ALL-CAPS
    # level ("WARN") and a lower-case word of address stay non-names, and an
    # unstamped line keeps the known-name requirement because "Warning:"
    # shares the shape.
    if _PROCESS_SUFFIX.search(words[0]):
        return False
    first = name.split()[0]
    return stamped and first[:1].isupper() and not first.isupper()


# English process nouns are an open class: any verb takes -er or -or, any
# action a gerund. A one-word speaker shaped like one is a log label, not a
# name, unless the name lists hold it ("Alexander", "Ruby"); the cost is a
# name like Hunter or Oliver, which the lists do not carry.
_PROCESS_SUFFIX = re.compile(r"(?:er|or|ing|ings|ry|ory|ion|sion|tion|ment|ance|ence|ity|ics|ware)$")


def _coordinated_names(text: str, found: list, code: _CodeContext) -> None:
    """Add names joined to a found name by a comma, "and", "dan" or "&"."""
    queue = list(found)
    while queue:
        _, end, _, _ = queue.pop()
        match = _COORDINATED.match(text, end)
        if not match or match.group("name").split()[0].lower() not in _KNOWN_NAME_WORDS:
            continue
        before = len(found)
        _emit(text, match.start("name"), match.end("name"), 0.62, "coordinated", found, code)
        queue.extend(found[before:])


_CONNECTOR_WORDS = frozenset({c.lower() for c in CONNECTORS} | {"bt"})


def _patronymic_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Trim a bare patronymic to the name.

    Before the connector, words count from the first known name or name prefix
    ("Saya Rosli bin Ismail" is "Rosli bin Ismail"); the word next to the
    connector always stays. After it, a closing day, month or state is dropped.
    """
    words = list(re.finditer(r"\S+", text[start:end]))
    at = next(i for i, w in enumerate(words) if w.group().lower() in _CONNECTOR_WORDS)
    first = next(
        (i for i, w in enumerate(words[:at - 1])
         if w.group().lower().rstrip(".") in _KNOWN_NAME_WORDS or w.group().lower().rstrip(".") in _PREFIX_WORDS),
        at - 1,
    )
    last = len(words) - 1
    while last > at + 1 and words[last].group().lower() in NOT_NAMES:
        last -= 1
    return start + words[first].start(), start + words[last].end()


def _plain_name_word(word: str) -> bool:
    """A capitalised word that is not a title, cue, function word or known non-name."""
    lower = word.lower()
    vetoes = (_TITLE_WORDS, _CUE_WORDS, FUNCTION_WORDS, NOT_NAMES, ORG_WORDS, PLACE_WORDS, CODE_WORDS, TEAM_WORDS)
    return not any(lower in veto for veto in vetoes)


_CAPS_RUN = re.compile(
    r"(?<![\w.])(?:[A-Z][A-Z'\u2019/]+\.?|[A-Z]\.)(?:[ \t]+(?:[A-Z][A-Z'\u2019/]+\.?|[A-Z]\.))*(?![\w])"
)
_CAPS_TITLES = {tuple(title.upper().split()) for title in RANK_TITLES}
_CAPS_TITLE_LENGTHS = sorted({len(t) for t in _CAPS_TITLES}, reverse=True)


def _caps_names(text: str, found: list, code: _CodeContext) -> None:
    """Names in an all-caps run, as on forms: "ENCIK ROSLAN", "SITI AMINAH",
    "ROSLI ISMAIL", "KARPAL SINGH". A title, a name prefix, two known name
    words or a closing SINGH/KAUR is the evidence; any known non-name word in
    the candidate rules it out, and past two words only known names count."""
    for run in _CAPS_RUN.finditer(text):
        words = list(re.finditer(r"\S+", run.group()))
        keys = [w.group().rstrip(".").upper() for w in words]
        i, titled = 0, False
        while i < len(words):
            size = next((n for n in _CAPS_TITLE_LENGTHS if tuple(keys[i:i + n]) in _CAPS_TITLES), 0)
            if size:
                i, titled = i + size, True
                continue
            for k in range(min(4, len(words) - i), 0, -1):
                cand = [key.lower() for key in keys[i:i + k]]
                if not all(_plain_name_word(c) and c not in _CONNECTOR_WORDS for c in cand):
                    continue
                known = [c in _KNOWN_NAME_WORDS or c in _PREFIX_WORDS for c in cand]
                # Past the first two words, only known names extend a name.
                if not all(known[2:]):
                    continue
                if (titled and (k > 1 or known[0])) or (k > 1 and (
                        cand[0] in _PREFIX_WORDS or all(known) or cand[-1] in ("singh", "kaur"))):
                    start = run.start() + words[i].start()
                    _emit(text, start, run.start() + words[i + k - 1].end(), 0.62, "caps_name", found, code)
                    i += k
                    break
            else:
                i += 1
            titled = False


def _signature_ok(name: str) -> bool:
    """A signature line names a person, not a team, and a lone word must be a known name."""
    words = [word.lower() for word in name.split()]
    if any(word in veto for word in words for veto in _NOT_A_PERSON_WORDS):
        return False
    return len(words) > 1 or words[0] in _KNOWN_NAME_WORDS


def _cue_name_ok(name: str) -> bool:
    """A name after a cue that opens with a word surname needs corroboration too."""
    return len(name.split()) < 2 or _surname_corroborated(name)


def _lower_name_end(match: re.Match[str]) -> int | None:
    """End of a lower-case name after a cue, or None when it is not a name."""
    words = list(re.finditer(r"[a-z]+", match.group("name")))
    text = [word.group() for word in words] + [""]

    def syllable_pair(i: int) -> bool:
        return text[i] in _LOWER_SYLLABLES and (text[i + 1] in _LOWER_SYLLABLES or i > 0 and (
            text[i - 1] in _LOWER_SYLLABLES or text[i - 1] in _LOWER_CHINESE_SURNAMES))

    # A surname opens a name only when a given name follows ("tan wei ming").
    surname_first = text[0] in _LOWER_CHINESE_SURNAMES and text[1] in _LOWER_GAZETTEER
    if text[0] not in _LOWER_GIVEN and not syllable_pair(0) and not surname_first:
        return None
    last = words[0]
    for i, word in enumerate(words[1:], start=1):
        if text[i] not in _LOWER_GIVEN and text[i] not in _LOWER_SURNAMES and not syllable_pair(i):
            break
        last = word
    return match.start("name") + last.end()


def _person_candidates(text: str) -> Iterable[tuple[int, int, float, dict]]:
    found: list[tuple[int, int, float, dict]] = []
    code = _CodeContext(text)
    for match in _TITLE_RULE.finditer(text):
        _emit(text, match.start("name"), match.end("name"), 0.74, "title_prefix", found, code)
    for match in _INITIALS_RULE.finditer(text):
        if match.group("name").lower() in _KNOWN_NAME_WORDS:
            nxt = match.group("next")
            end = match.end() if nxt and nxt.lower() in _KNOWN_NAME_WORDS else match.end("name")
            _emit(text, match.start(), end, 0.62, "initials", found, code)
    for match in _SIKH_RULE.finditer(text):
        lead, given, family = match.group("lead"), match.group("given"), match.group("family")
        if not _plain_name_word(given):
            continue
        start = match.start("lead") if lead and lead.lower() in _KNOWN_NAME_WORDS else match.start("given")
        end = match.end("family") if family and _plain_name_word(family) else match.end("marker")
        _emit(text, start, end, 0.66, "sikh_name", found, code)
    for match in _PATRONYMIC_RULE.finditer(text):
        _emit(text, *_patronymic_bounds(text, match.start(), match.end()), 0.70, "patronymic", found, code)
    for match in _INDIAN_RULE.finditer(text):
        if match.group("second").lower() not in NOT_NAMES:
            _emit(text, match.start(), match.end(), 0.62, "indian_given_pair", found, code)
    for match in _MALAY_PAIR_RULE.finditer(text):
        if match.group("second").lower() not in NOT_NAMES:
            _emit(text, match.start(), match.end(), 0.62, "malay_given_pair", found, code)
    for match in _WESTERN_PAIR_RULE.finditer(text):
        if match.group("second").lower() not in NOT_NAMES:
            _emit(text, match.start(), match.end(), 0.62, "western_given_pair", found, code)
    for match in _CAPS_PATRONYMIC_RULE.finditer(text):
        _emit(text, *_patronymic_bounds(text, match.start(), match.end()), 0.72, "patronymic_caps", found, code)
    for match in _PREFIX_RULE.finditer(text):
        _emit(text, match.start(), match.end(), 0.64, "name_prefix", found, code)
    for match in _CHINESE_RULE.finditer(text):
        if _surname_corroborated(match.group()):
            _emit(text, match.start(), match.end(), 0.62, "chinese_surname", found, code)
    for match in _CAPS_SURNAME_RULE.finditer(text):
        if _surname_corroborated(match.group()):
            _emit(text, match.start(), match.end(), 0.60, "chinese_surname_caps", found, code)
    for match in _GIVEN_SURNAME_RULE.finditer(text):
        _emit(text, match.start(), match.end(), 0.62, "given_plus_surname", found, code)
    for match in _CHINESE_GIVEN_PAIR_RULE.finditer(text):
        _emit(text, match.start(), match.end(), 0.62, "chinese_given_pair", found, code)
    for match in _INDIAN_SECOND_RULE.finditer(text):
        if _father_name_ok(text, match.start(), match.group("first")):
            _emit(text, match.start(), match.end(), 0.62, "indian_father_name", found, code)
    for match in _MALAY_SECOND_RULE.finditer(text):
        if _father_name_ok(text, match.start(), match.group("first")):
            _emit(text, match.start(), match.end(), 0.62, "malay_father_name", found, code)
    for match in _CUE_FOR_NAME.finditer(text):
        if match.group("cue").lower() in _LABEL_CUES and (
            ":" in match.group("sep") or text.startswith(":", match.end("name"))
        ):
            # "Nama: ..." and "Nama Syarikat: ..." are field labels, not a name.
            continue
        name = match.group("name")
        if " " not in name and _names_a_thing(text, match.start("name"), match.end("name")):
            continue
        if _cue_name_ok(name):
            _emit(text, match.start("name"), match.end("name"), 0.66, "addressee", found, code)
    for match in _CUE_GENERIC_NAME.finditer(text):
        name = match.group("name")
        if " " not in name and _names_a_thing(text, match.start("name"), match.end("name")):
            continue
        if _cue_name_ok(name):
            _emit(text, match.start("name"), match.end("name"), 0.64, "addressee_after_preposition", found, code)
    for match in _REPORTER_RULE.finditer(text):
        _emit(text, match.start("name"), match.end("name"), 0.62, "reporter", found, code)
    for match in _SIGNATURE_RULE.finditer(text):
        if _signature_ok(match.group("name")):
            _emit(text, match.start("name"), match.end("name"), 0.66, "signature", found, code)
    for match in _CHAT_SPEAKER_RULE.finditer(text):
        if _speaker_ok(match.group("name"), bool(match.group("stamp"))):
            _emit(text, match.start("name"), match.end("name"), 0.64, "chat_speaker", found, code)
    for match in _CUE_FOR_LOWER.finditer(text):
        end = _lower_name_end(match)
        if end is not None:
            _emit(text, match.start("name"), end, 0.62, "lowercase_addressee", found, code)
    _caps_names(text, found, code)
    _coordinated_names(text, found, code)
    phrases = [m.span() for m in _NOT_NAME_PHRASE.finditer(text)]
    if phrases:
        found = [item for item in found if not any(a <= item[0] and item[1] <= b for a, b in phrases)]
    # Longest span wins when two rules cover the same text; keep the earliest.
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    kept: list[tuple[int, int, float, dict]] = []
    for item in found:
        if kept and item[0] < kept[-1][1]:
            continue
        kept.append(item)
    return kept


# --------------------------------------------------------------------------- #
# Labelled fields ("Nama: Ahmad bin Ali"). The value must be shaped like a name;
# a field label alone does not make "name: str | None" a person. The bare
# English "name" also labels tools, jobs and packages in code and config, so a
# value under it needs more: a known name or name structure, or two or more
# words that fill the whole field. A lower-case "name:" key that is indented or
# opens a list item is a config key, so only a known name or structure counts.
# --------------------------------------------------------------------------- #
_LABEL_WORD = rf"(?:[A-Z][a-z']{{1,20}}(?:-[A-Z][a-z]{{1,20}})?|[A-Z]{{2,20}}|{_CONNECTOR})"
_LABEL_RULE = re.compile(
    rf"(?<![\w])(?P<label>(?i:nama penuh|full name|nama|name))[ \t]*[:=][ \t]*"
    rf"(?P<value>(?:[A-Z][a-z']{{1,20}}(?:-[A-Z][a-z]{{1,20}})?|[A-Z]{{2,20}})(?:[ \t]+{_LABEL_WORD}){{0,5}})"
    r"(?![\w(\[<=`'\"]|\.\w)"
)
_LABEL_EVIDENCE = frozenset({
    *(w.lower() for w in (*_WESTERN_NAMES, *_MALAY_NAMES, *_INDIAN_NAMES, *_CHINESE_SYLLABLES, *_SURNAMES)),
    *(p.lower() for p in NAME_PREFIXES), *(c.lower() for c in CONNECTORS), *_TITLE_WORDS,
})
_FIELD_END = re.compile(r"[ \t]*(?:$|[,;|\t]|[ \t]{2})", re.M)

# Fields labelled with a person's role on forms, tickets and case notes
# ("Penerima: ...", "Saksi 1: ...", "Approved by: ..."), optionally as
# "Nama <role>" or "<role> name".
ROLE_LABELS = (
    "pemohon", "penerima", "penjamin", "penjaga", "waris", "saksi", "pengadu", "pemandu", "pemilik",
    "penyewa", "pelajar", "pekerja", "pesakit", "suspek", "mangsa", "ibu", "bapa", "suami", "isteri",
    "ibu/bapa/penjaga", "wakil", "pelapor", "pengirim", "applicant", "recipient", "beneficiary",
    "guardian", "witness", "complainant", "driver", "owner", "tenant", "landlord", "employee",
    "student", "patient", "customer", "requester", "reporter", "assignee", "approver", "sender",
    "contact person", "emergency contact", "next of kin", "attention", "attn", "father", "mother",
    "spouse", "parent", "reported by", "requested by", "approved by", "prepared by", "checked by",
    "verified by", "submitted by", "assigned to", "updated by", "created by", "opened by",
    "signed by", "delivered to",
)
_ROLE = "(?:" + "|".join(re.escape(r) for r in sorted(ROLE_LABELS, key=len, reverse=True)) + ")"
_ROLE_LABEL_WORDS = frozenset(word for label in ROLE_LABELS for word in re.split(r"[ /]", label))
_ROLE_LABEL_RULE = re.compile(
    rf"(?<![\w])(?i:(?:nama[ \t]+)?{_ROLE}(?:[ \t]+name|'s[ \t]+name)?)(?:[ \t]+\d)?[ \t]*:[ \t]*{_TITLES_BEFORE}"
    rf"(?P<value>(?:[A-Z][a-z']{{1,20}}(?:-[A-Z][a-z]{{1,20}})?|[A-Z]{{2,20}})(?:[ \t]+{_LABEL_WORD}){{0,5}})"
    r"(?![\w(\[<=`'\"]|\.\w)"
)
# A role value may be followed by a note or an address: "(spouse)", "<ext 4412>".
_ROLE_FIELD_END = re.compile(r"[ \t]*(?:$|[,;|\t(<]|[ \t]{2})", re.M)


def _role_value_ok(text: str, value: str, end: int) -> bool:
    """A role field holds a person: no team, place or company words, and either
    a known name or name structure, or two or more words that fill the field."""
    words = [word.lower() for word in value.split()]
    vetoes = (*_NOT_A_PERSON_WORDS, FUNCTION_WORDS, CODE_WORDS)
    if any(word in veto for word in words for veto in vetoes):
        return False
    if any(word in _LABEL_EVIDENCE for word in words):
        return True
    return len(words) > 1 and bool(_ROLE_FIELD_END.match(text, end))


def _after_titles(text: str, start: int, end: int) -> int:
    """Start of a field value past any leading titles, in any case ("ENCIK ROSLAN")."""
    words = list(re.finditer(r"\S+", text[start:end]))
    keys = [w.group().rstrip(".").upper() for w in words]
    i = 0
    while i < len(words) - 1:
        size = next((n for n in _CAPS_TITLE_LENGTHS if tuple(keys[i:i + n]) in _CAPS_TITLES), 0)
        if not size or i + size >= len(words):
            break
        i += size
    return start + words[i].start() if words else start


def person_label_candidates(text: str) -> Iterable[tuple[int, int, float, dict]]:
    found: list[tuple[int, int, float, dict]] = []
    code = _CodeContext(text)
    for match in _LABEL_RULE.finditer(text):
        start, end = match.span("value")
        start = _after_titles(text, start, end)
        words = [word.lower() for word in match.group("value").split()]
        label = match.group("label")
        if label.lower() == "name" and not any(word in _LABEL_EVIDENCE for word in words):
            line_start = code.line_start(match.start())
            config_key = label == "name" and bool(re.fullmatch(r"[ \t]+|[ \t]*-[ \t]+", text[line_start:match.start()]))
            if config_key or len(words) < 2 or not _FIELD_END.match(text, end):
                continue
            # "Name: Billing Service" names a thing.
            if any(word in veto for word in words for veto in _NOT_A_PERSON_WORDS):
                continue
        if any(word in CODE_WORDS for word in words) or code.covers(start, end):
            continue
        score = 0.70 + boost_for(text, start, end, ("nama", "name"), max_boost=0.2)
        found.append((start, end, score, {"raw": text[start:end]}))
    for match in _ROLE_LABEL_RULE.finditer(text):
        start, end = match.span("value")
        start = _after_titles(text, start, end)
        if _role_value_ok(text, text[start:end], end) and not code.covers(start, end):
            found.append((start, end, 0.70, {"raw": text[start:end]}))
    return found


PERSON_NAMES = FunctionRecognizer(
    _person_candidates,
    entity_type="PERSON",
    category="identity",
    sensitivity="medium",
    base_score=0.66,
    name="person_names",
)
