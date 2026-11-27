# Person-name vocabulary

Person-name detection (`src/tapisan/analyzer/recognizers/person.py`) is
rule-based. Structure does most of the work: honorifics, patronymic
connectors, name prefixes, initials, cue words, signatures, labelled fields.
Word lists corroborate a capitalised run that has no such structure. This page
records where every list comes from, the rule that selected it, its cutoff and
its size, so a reviewer can rebuild it and check that no entry was added to fit
a particular sentence.

Sourced name lists come from public references with a stated cutoff. They are
never extended by hand. Lists of titles, place words, cue words and veto words
are closed classes of ordinary words, not names. For those this page states the
source where one exists, or else the rule they were compiled by.

The pages were fetched on 2026-11-22 (UTC+8). `scripts/derive_vocab.py`
(standard library only) fetches the cited pages again, applies the rules
below, and prints each block with its source, rule and size; with `--check` it
compares every block with `person.py`, entry by entry and in order, and exits
non-zero on a difference. On 2026-11-22 every block matched. A block that
stops matching means the source changed; the fix is a new fetch date and a
re-derived block, not a hand edit. `--save DIR` keeps the fetched pages and
`--pages DIR` re-runs from them.

## Sourced name lists

The main source is [malaysiannames.com](https://malaysiannames.com/), which
publishes the Jabatan Pendaftaran Negara (JPN) name-popularity data from
[data.gov.my](https://data.gov.my/) under CC BY 4.0. Its category pages list
names in JPN frequency order, 120 per page (`/page/N/`). After the ranked
entries some categories continue with an unranked A–Z catalogue, and no cutoff
reaches into that tail.

| Block | Source page | Selection rule and cutoff | Entries |
|---|---|---|---:|
| `JPN_MALAY_GIVEN` | `/en/malay-names/`, pages 1–2 | The 240 most common entries in JPN order, split into words, deduplicated, with the words already in `NAME_PREFIXES` removed | 211 |
| `JPN_INDIAN_GIVEN` | `/en/indian-names/`, page 1 | The 93 ranked entries before the unranked A–Z catalogue (which starts at "Aanchal") | 93 |
| `JPN_CHINESE_SYLLABLES` | `/en/chinese-names/`, page 1 | The syllables of the 120 most common two-syllable given names, deduplicated | 122 |
| `JPN_WESTERN_GIVEN` | `/en/western-names/` | Every entry; the category has 94 | 94 |
| `JPN_CHINESE_SURNAMES` | `/en/chinese-surnames/` | Every entry (156) except "Ah", which is a given-name particle, not a surname | 155 |
| `DIALECT_SURNAMES` | `/en/chinese-names/dialects/` | Every romanised spelling in the "One character, five spellings" table (14 surname characters, Hokkien to Foochow) | 52 |
| `SSA_WESTERN_GIVEN` | US Social Security Administration, [popular names of the 1980s](https://www.ssa.gov/oact/babynames/decades/names1980s.html) (fetched through web.archive.org, because ssa.gov refuses scripted requests) | The top 100 male and top 100 female names. The JPN category lacks many English given names common in Malaysia (Steven, Jessica, Andrew) | 200 |

When the blocks are merged, an entry that is also a connector or a one-word
honorific is dropped. That removes "Bin" and "Puan" from the Chinese syllables
(`_NOT_VOCABULARY`).

The 1.4.4 seed lists stay as they were: `CHINESE_SURNAMES` (31),
`CHINESE_GIVEN` (30), `INDIAN_GIVEN` (16), `INDIAN_GIVEN_NAMES` (28),
`WESTERN_GIVEN` (24), `MALAY_GIVEN_CAPS` (31), `MALAY_GIVEN` (38, lower case)
and `WESTERN_SURNAMES` (22). They were compiled by hand before this change and
their source was not recorded. Nothing was added to them. The rules use each
seed list merged with its sourced block.

### Names that are also words

Some sourced names are also everyday words, and these get narrower roles.

| Block | Rule | Entries |
|---|---|---:|
| `EVERYDAY_NAMES` | Names in the sourced blocks that are also an everyday English or Malay word, a month, or a place-name element: Abu (ash), Bakar, Mat, Shah (Shah Alam), Amin, Sri, Said, Man, Sham, Sultan, Hakim (judge), Arif, Rahmat, Grace, May, June, Ruby, Dean, Jean, Flora, Mark, Marshall, Sonny, Chad, Jordan, Austin, Frank, Christian, Heather, Amber, Crystal, April, Holly, Brandy, Misty, Victoria, Chelsea, Brooke, Jasmine, Dana (Malay "fund"). They count as evidence inside a name but never open one, and they are never read in lower case | 40 |
| `_LOWER_AMBIGUOUS` | Given names that are common lower-case words, excluded from lower-case matching only. Seed: mark, grace. Added in 1.4.5: nor, ain, putri, hajar, hidayah, rahmah, sai. Added after checking every lower-case name in the gazetteer for Malay common nouns: rahim (womb), sara (as in sara hidup), yasin (the recitation), kasturi (musk) | 13 |
| `WORD_SURNAMES` | Surnames that are also English or Malay words ("Low Priority", "Tong Sampah", "Yang Penting", "Ang Pow"). After one of these, a run is a name only when a known Chinese given name or surname follows. Seed: 8. Added: 37 spellings from the sourced surname blocks, chosen by the same rule | 45 |

Lower-case Chinese syllables count only in pairs ("mei ling"), or right after a
surname, because many are words on their own ("seng", "wing", "sin").

## Titles and prefixes

"Sourced" means every entry of the row comes from the cited page by the stated
rule. "Author-compiled" means the entries were chosen by the project's authors
by the stated rule, with no external list behind them.

| Block | Basis | Source | Rule | Entries |
|---|---|---|---|---:|
| `RANK_TITLES`, 1.4.4 seed | Author-compiled | Seed, source not recorded | Malaysian honorifics and English forms of address | 36 |
| `RANK_TITLES`, police | Sourced | ms.wikipedia ["Polis Diraja Malaysia"](https://ms.wikipedia.org/wiki/Polis_Diraja_Malaysia), Pangkat PDRM table; en.wikipedia ["Royal Malaysia Police"](https://en.wikipedia.org/wiki/Royal_Malaysia_Police), Police ranks | Every rank name and abbreviation used before a name. Two-letter abbreviations (CP, SI, SM) are left out as too ambiguous | 29 |
| `RANK_TITLES`, armed forces | Sourced | en.wikipedia ["Malaysian Armed Forces ranks and insignia"](https://en.wikipedia.org/wiki/Malaysian_Armed_Forces_ranks_and_insignia) | Malay rank names, plus the English short forms Captain, Capt, Lt, Col, Lt Col. English ranks that are everyday words (Major, General, Private, Commander) are left out | 25 |
| `RANK_TITLES`, styles | Sourced | en.wikipedia ["Malay styles and titles"](https://en.wikipedia.org/wiki/Malay_styles_and_titles) | Yang Amat Berhormat, Yang Berhormat, Yang Berbahagia, YAB, YB, YBhg, Hj, Hjh, and the Sabah and Sarawak titles Datuk Seri Panglima, Datuk Patinggi, Datuk Amar, Dato' Seri Utama, Dato' Seri Diraja | 13 |
| `RANK_TITLES`, terms of address | Sourced | en.wiktionary entries cikgu, doktor, saudara, saudari, kak, kakak, pakcik, makcik | Those eight words, used directly before a name | 8 |
| `RANK_TITLES`, short forms and variants | Author-compiled | none | Short forms and variants of the sourced titles: Tn, Mdm, Sdr, Sdri, Profesor, Profesor Madya, Prof Madya, Datuk Sri | 8 |
| `RANK_TITLES`, Manglish and clergy | Author-compiled | none | Uncle, Aunty, Auntie; Pastor, Rev, Reverend | 6 |
| `RANK_TITLES`, compound job titles | Author-compiled | Malay public-service job titles | Guru Besar, Cikgu Besar, Doktor Pakar, Ketua Kampung, Penghulu, Ketua Polis Daerah, Ketua Polis Negeri. Listed so that the noun inside one ("Besar", "Pakar") is not read as a name | 7 |
| `NAME_PREFIXES` | Seed author-compiled (19); 2 sourced | "Md" from en.wikipedia ["Malay names"](https://en.wikipedia.org/wiki/Malay_names) (Muhd., Mohd., Md. abbreviate Muhammad); "Abang", a Sarawak name element ("Abang Abdul Rahman Zohari Abang Openg", "Malay styles and titles") | Prefixes that are part of the name and stay inside the span | 21 |
| `CONNECTORS` | Author-compiled | Seed (11), plus "bt" and "binte", the unpunctuated and Singapore spellings of binti | Patronymic connectors. A capital "B." does not count, because it is an initial | 13 |

All titles stay outside the span. Kinship words used as titles (Kak, Pakcik)
need a capitalised name after them, and a candidate that opens with a pronoun
or a preposition is vetoed (`FUNCTION_WORDS`). A candidate that opens with a
job, school subject, workplace or service (`ROLE_NOUNS`, below), even after a
name prefix, names a role: "Makcik Kantin", "Cikgu Disiplin", "Abang Grab".

## Place, organisation and veto words

These are author-compiled closed classes. Every one of them is scoped to the
phrase around a candidate, never to a window of characters. None holds a word
of any name list; a test checks that.

| Block | Rule | Scope | Entries |
|---|---|---|---:|
| `PLACE_WORDS` | Seed (44), plus 24 Malay institution and settlement heads (kolej, pusat, politeknik, sk, smk, sjk, sjkc, sjkt, smjk, kampong, bandar, pekan, pulau, sungai, gunung, tasik, padang, gereja, kuil, tokong, pangsapuri, kondominium, felda, lapangan), plus the Malay word for each English noun in `PLACE_SUFFIXES` the list lacked (bangunan, ladang, hotel, perpustakaan, muzium, kelab, rumah, istana, pelabuhan, jeti) and the Klang Valley rail systems that head a station name (lrt, mrt, ktm, monorel, monorail, brt, erl) | A name is suppressed only inside the capitalised run that the word heads. A comma, a lower-case word or a form of address ends the run, and a role head ("Ketua") makes it a job title instead | 85 |
| `STREET_WORDS` | Street heads (jalan, jln, lorong, lebuh, lebuhraya, persiaran, taman, kampung, kg), the rail systems above and stesen | Also count in lower case, but only directly before the candidate ("turun monorail Raja Chulan") | 17 |
| `PLACE_SUFFIXES` | English nouns that close a place named after a person (road, street, park, mosque, building, town…; 28), plus nouns that close the name of a development, facility or landmark in Malaysian English (walk, harbour, city, exchange, mall, residence, heights, court, junction, sentral, club, house, market, complex, village, bay, gate, terminal…; 38) | Only as the last word of the span, or of the capitalised run that continues it | 66 |
| `ORG_HEADS` | Malay words that head a business name (kedai, restoran, warung, gerai, syarikat, perniagaan, butik; 7) or an institution (yayasan, persatuan, pertubuhan, koperasi, pos; 5) | Same scope as `PLACE_WORDS` | 12 |
| `ORG_WORDS` | Seed (43), plus company-type nouns of courier, retail and food businesses (express, ekspres, logistics, courier, cargo, freight, delivery, mart, store, stores, supermarket, hypermarket, pharmacy, bakery, catering, travel, tours; 17) | The span, the word after it, or the capitalised run that continues it. A name before "&" is a firm only when the partner is a single word or holds a company word | 60 |
| `NOT_NAMES` | Seed (73), plus 16 group and department nouns used in salutations (team, everyone, customer, department, members, service…) | The candidate is, or ends with, the word | 89 |
| `NOT_NAME_PHRASES` | Fixed phrases made of name words, in five groups: place names (hong kong, ho chi minh; 2); romanised Chinese festival and greeting phrases used in Malaysian English and Malay (gong xi fa cai and its Cantonese and Hokkien spellings, chap goh mei, cheng beng, qing ming, yee sang, lou sang, yam seng, ang pow…; 27); practices and games (tai chi, qi gong, feng shui, kung fu, mah jong…; 8); dishes (bak kut teh, char kway teow, wan tan mee, chee cheong fun, yong tau foo, dim sum…; 28); Malay fixed compounds that open with a title or a surname (saudara mara, sahabat handai, prebet sapu, teh tarik…; 7) | A candidate that lies inside an occurrence of the phrase. A name that runs past it ("Cheng Beng Huat") is judged as usual | 72 |
| `FUNCTION_WORDS` | Malay and English pronouns, determiners, prepositions and conjunctions | The candidate's first word | 61 |
| `TEAM_WORDS` | Five groups: the 1.4.5 seed of department and function nouns and automated chat senders (support, finance, admin, system, bot…; 24); nouns for an organisational unit (team, squad, crew, division, section, branch, council, board, pasukan, kumpulan, sektor, cawangan, jawatankuasa…; 19); the business functions a department or team is named after, in English and Malay (talent, acquisition, recruitment, payroll, billing, credit, control, compliance, audit, security, data, experience, platform, sumber, manusia, perolehan, keselamatan, kualiti, latihan…; 77); automated processes that sign a record or message, and the services that speak in a log line (script, job, cron, scheduler, pipeline, sync, import, migration, backup, webhook, noreply, server, gateway, payment, build, queue, deployment…; 28); runtime and infrastructure components that appear as the speaker in system log lines (database, redis, postgres, nginx, docker, kubernetes, session, token, cache, router, request, response, builder, scanner, engine, kernel, mysql, kafka…; 157) | Any word of a signature line, a chat speaker, a role field or a labelled name; the candidate's last word anywhere | 305 |
| `ROLE_NOUNS` | Occupation and position nouns: English positions and occupations (manager, director, officer, executive, assistant, secretary, chairman, president, supervisor, clerk, engineer, teacher, nurse, guard, cleaner, driver, rider, minister, speaker…; 91); Malay positions and occupations (pengurus, pengarah, pegawai, pentadbir, penolong, setiausaha, pengerusi, ketua, guru, jururawat, pengawal, jaga, pemandu, posmen, menteri…; 51); rank words inside a position title (senior, general, managing, deputy, besar, kanan, urusan, tadbir…; 13); school subjects of the KSSR and KSSM curricula and teachers' duties (matematik, sains, sejarah, bahasa, kelas, disiplin, kaunseling, sukan…; 23); workplaces a worker is named after (kantin, kafe, pantry, dapur, kaunter, lobi…; 12); delivery and ride-hailing services in Malaysia (grab, foodpanda, lalamove, shopeefood, maxim, indrive, airasia; 7) | A candidate that opens with one, even after a name prefix; a candidate made only of title, place, team and job words; any word of a signature line, a chat speaker, a role field or a labelled name | 197 |
| `TERM_HEADS` | Malay common nouns that head a religious term (surah, ayat, kitab, hadis, solat, doa, zikir, tahlil, fardu, sunat, wajib…) or the name of an aid programme (tunai, bantuan, sumbangan, skim, tabung, biasiswa, elaun, zakat, asas…) | The first word of the father-name rules, where it would otherwise be trusted as an unlisted given name ("Surah Yasin", "Fardu Ain") | 31 |
| `LOG_LABELS` | Log severity levels from syslog (RFC 5424, section 6.2.1: emergency, alert, critical, error, warning, notice, informational, debug), Python logging, log4j (trace, fatal) and java.util.logging (severe, config, fine, finer, finest), with their usual short forms (emerg, crit, err, warn, info); and the English and Malay words that title a notice (note, reminder, update, announcement, status, summary, notification, nota, notis, peringatan, makluman, pengumuman, amaran, perhatian, kemaskini) | Any word of a chat speaker, a signature line, a role field or a labelled name | 35 |

## Rules that use structure instead of a list

Three 1.4.5 false-name classes are handled by the shape of the text, not by a
list of the words that triggered them.

- **Chat speakers.** A bracket counts as a chat stamp only when it holds a
  clock, with only date-and-time punctuation, an ISO `T` or a month name
  around it (`[10:42]`, `[24/11/2026, 14:03]`, `[12/03/24, 10:42:13 PM]`);
  `[INFO]`, `[db-01]`, `[v1.02]` and `[build 12:34 completed]` open log lines.
  A stamped speaker of two or three name-shaped words counts, and so does a
  one-word speaker that is a known name, or a single Titlecase word that no
  veto list holds and that is not shaped like an English process noun: the
  endings `-er`, `-or`, `-ing` and their kin mark the labels log lines mint
  freely (`Builder:`, `Syncing:`). The cost is names the lists do not carry
  that share an ending (`Hunter`, `Oliver`), which are then treated as log
  labels too. An ALL-CAPS word, a lower-case word and an unstamped single
  word do not count, because `Warning:`, a form of address and `Reminder:`
  share the speaker shape.
- **"from A to B".** Both ends of `from A to B` (or `dari A ke B`) are one kind
  of thing. When a lone given name after a cue sits at one end and the other end
  is a capitalised word that is not a known name ("from Travis to GitHub", "from
  Celsius to Kelvin"), neither end is a person. A verb in the same clause that
  converts a thing's language, platform, format or unit (`CONVERSION_VERBS`:
  convert, port, rewrite, transpile, compile, migrate, upgrade, downgrade,
  switch, with their inflections; 37) makes the word its target ("port the code
  to Julia").
- **Father's names.** The father-name rules accept an unlisted capitalised word
  before a known name ("Khatijah Azmi"). That pair must open its capitalised
  run: a capitalised word joined to it from the left, other than a title, cue,
  role label, job or function word, makes it the tail of a longer proper noun
  ("Sumbangan Tunai Rahmah", "Monorail Sultan Ismail").

## Cue words and labels

| Block | Rule | Entries |
|---|---|---:|
| `STRONG_CUES` | Seed (41), plus thanks and apology phrases (terima kasih, thank you, sorry) and report phrases that introduce a name (dikenali sebagai, known as, bernama) | 47 |
| `GENERIC_CUES` | Seed (10), plus by, with, inform, remind, tell, pm, jumpa. A name after one of these needs a known given name, prefix, surname or title | 17 |
| `REPORTING_VERBS` | Malay and English verbs that follow a speaker (kata, cakap, bagitau, said, told, called…). Only a known given name before one counts | 18 |
| `VALEDICTIONS` | Closing lines of letters and email (regards, sincerely, yang benar, salam hormat…). The next line is a signature only when it holds nothing but a name, has no team, job, company, place or log word, and, if it is a single word, is a known name | 22 |
| `ROLE_LABELS` | Person roles that label form fields (penerima, saksi, beneficiary, approved by…). The value must have no team, job, place, company or log word, and must hold a known name or name structure, or two or more words that fill the field | 64 |
| `LOWER_ADDRESS_CUES` | Lower-case forms of address that cue a lower-case known name ("kak siti") | 31 |

## Rebuilding

Every sourced block above is rebuilt from the cited pages by
`python scripts/derive_vocab.py`, which prints each block with its rule and
count; `--check` compares the result with `person.py` and also prints the size
of every author-compiled closed class, so the tables on this page can be
checked against the code. A new list or a deeper cutoff needs a stated rule and
a row on this page, not a hand edit.
