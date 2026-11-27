"""Person-name rules: structure, honorifics, scoped vetoes and sourced vocabulary.

Every name below comes from the external sources listed in docs/NAMES.md (the
JPN name-popularity data published on malaysiannames.com, and the Wikipedia
pages cited there). None was invented to fit a rule.
"""

from __future__ import annotations

import pytest

from tapisan.analyzer import AnalyzerEngine
from tapisan.analyzer.recognizers import person as _person


@pytest.fixture(scope="module")
def my():
    return AnalyzerEngine(["MY"], score_threshold=0.5)


def persons(engine, text):
    return [s.text for s in engine.analyze(text) if s.entity_type == "PERSON"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nur Fatihah bt Hakim telah membuat aduan.", ["Nur Fatihah bt Hakim"]),
        ("Pemilik: Zarina bt Rozita", ["Zarina bt Rozita"]),
        ("ZARINA BT ROZITA\nNO. 12, JALAN SETIA 3", ["ZARINA BT ROZITA"]),
        ("Hajar binte Ismail signed the form.", ["Hajar binte Ismail"]),
    ],
)
def test_bt_and_binte_are_connectors(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hi Puan Zarina, boleh saya dapatkan salinan IC?", ["Zarina"]),
        ("Assalamualaikum Encik Zubir, saya ingin bertanya.", ["Zubir"]),
        ("Dear Mr Fong Kok Leong, your appointment is confirmed.", ["Fong Kok Leong"]),
        ("Dear Ms Kavitha Ramasamy, the documents are ready.", ["Kavitha Ramasamy"]),
        ("Sila serahkan borang kepada Puan Noraini Azlina di kaunter 3.", ["Noraini Azlina"]),
        ("Dear Tan Sri Zulkifli, thank you for attending.", ["Zulkifli"]),
        ("Thanks Dr. Saravanan, noted.", ["Saravanan"]),
    ],
)
def test_honorific_after_a_cue_stays_outside_the_name(my, text, expected):
    assert persons(my, text) == expected


def test_cue_before_a_lone_honorific_is_not_a_name(my):
    assert persons(my, "Dear Sir, please find attached our proposal.") == []
    assert persons(my, "Hi Puan, boleh saya tanya?") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The regression guards: an everyday place noun earlier in the sentence.
        ("Pelajar kolej itu, Ahmad Faizal, hilang semalam.", ["Ahmad Faizal"]),
        ("Sila hubungi pusat khidmat atau Encik Rahman di talian.", ["Rahman"]),
        ("Saya dari pusat servis, nama saya Siti Aminah.", ["Siti Aminah"]),
        ("Saya dari pejabat daerah, nama saya Siti Aminah.", ["Siti Aminah"]),
        ("Sekolah kami diwakili oleh Muhammad Haziq.", ["Muhammad Haziq"]),
        ("Ketua Unit, Encik Rosli, akan meluluskan cuti anda.", ["Rosli"]),
        # A form of address ends a place phrase.
        ("Sila hubungi Pusat Khidmat Encik Rahman.", ["Rahman"]),
        # Places named after people.
        ("rumah dia kat jalan Tun Razak", []),
        ("Hantar dokumen ke Hospital Sultanah Aminah, Johor Bahru.", []),
        ("Anak saya belajar di SMK Tunku Abdul Rahman.", []),
        ("Tunku Abdul Rahman Park is closed for maintenance.", []),
        ("Mesyuarat diadakan di Dewan Tun Hussein Onn.", []),
        ("Kampung Haji Abdullah Hukum is near Mid Valley.", []),
    ],
)
def test_place_words_suppress_only_the_place_they_head(my, text, expected):
    assert persons(my, text) == expected


NEW_PLACE_WORDS = (
    "kolej", "pusat", "politeknik", "sk", "smk", "sjk", "sjkc", "sjkt", "smjk", "kampong",
    "bandar", "pekan", "pulau", "sungai", "gunung", "tasik", "padang", "gereja", "kuil",
    "tokong", "pangsapuri", "kondominium", "felda", "lapangan",
)


@pytest.mark.parametrize("word", NEW_PLACE_WORDS)
def test_new_place_word_leaves_a_later_name_alone(my, word):
    from tapisan.analyzer.recognizers.person import PLACE_WORDS

    assert word in PLACE_WORDS
    assert persons(my, f"Kami dari {word} itu, dan Encik Rosli akan datang.") == ["Rosli"]
    assert persons(my, f"Kami dari {word}, Siti Aminah akan datang.") == ["Siti Aminah"]
    assert persons(my, f"Kami ke {word.capitalize()} Siti Aminah semalam.") == []


def test_place_vocabulary_membership():
    from tapisan.analyzer.recognizers.person import PLACE_SUFFIXES, PLACE_WORDS, STREET_WORDS

    for word in ("jalan", "taman", "kompleks", "hospital", "sekolah", "unit", "seksyen", "kolej"):
        assert word in PLACE_WORDS
    for word in ("road", "street", "park", "mosque", "station"):
        assert word in PLACE_SUFFIXES
    assert {"jalan", "lorong", "taman"} <= STREET_WORDS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kawasan ini dijaga oleh Sarjan Kamarudin.", ["Kamarudin"]),
        ("Laporan disediakan oleh Inspektor Azmi Zakaria.", ["Azmi Zakaria"]),
        ("Lans Koperal Najwa Hussein cedera ringan dalam kejadian itu.", ["Najwa Hussein"]),
        ("Kes ini disiasat oleh ASP Rosli bin Ismail.", ["Rosli bin Ismail"]),
        ("Sgt. Murugan reported the case.", ["Murugan"]),
        ("Kapten Hafiz Rahman mengetuai pasukan menyelamat.", ["Hafiz Rahman"]),
        ("Lt Col Azmi Zakaria inspected the camp.", ["Azmi Zakaria"]),
        ("Prof. Madya Dr. Rohani Hashim akan menyampaikan ucaptama.", ["Rohani Hashim"]),
        ("YBhg. Dato' Sri Hj. Ismail bin Ali hadir.", ["Ismail bin Ali"]),
        ("YB Ganesan turun padang meninjau mangsa banjir.", ["Ganesan"]),
        ("Cikgu Hamidah tak datang hari ini.", ["Hamidah"]),
        ("Doktor Ganesan kata tak perlu masuk wad.", ["Ganesan"]),
        ("Kak Faridah dah sampai ke?", ["Faridah"]),
        ("Pakcik Ismail jual durian kat simpang tu.", ["Ismail"]),
        ("Uncle Kok Leong said the car can collect tomorrow.", ["Kok Leong"]),
        ("Mdm Lim Siew Ling will collect the keys.", ["Lim Siew Ling"]),
    ],
)
def test_ranks_and_terms_of_address_precede_a_name(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Kak, tolong ambil borang tu.",
        "Uncle tu dah balik ke?",
        "Sarjan yang bertugas tidak dapat dihubungi.",
        "Inspektor bertugas akan menghubungi anda.",
        "Cikgu kata esok cuti.",
        "The Inspector General of Police issued a statement.",
        "Kakak Saya Sakit",
        "Saya Setuju dengan cadangan itu.",
    ],
)
def test_a_rank_or_address_word_alone_is_not_a_name(my, text):
    assert persons(my, text) == []


def test_title_and_function_word_membership():
    from tapisan.analyzer.recognizers.person import FUNCTION_WORDS, RANK_TITLES

    for title in ("Sarjan", "Inspektor", "Lans Koperal", "ASP", "Kapten", "Cikgu", "Hj", "YBhg", "Mdm"):
        assert title in RANK_TITLES
    for word in ("saya", "kami", "dia", "the", "my"):
        assert word in FUNCTION_WORDS
    # A function word in front of a known name does not hide it.
    assert "Encik" in RANK_TITLES


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dia jumpa Encik Rosli semalam.", ["Rosli"]),
        ("Saya Rosli bin Ismail dari Bahagian Kewangan.", ["Rosli bin Ismail"]),
        ("My manager Tan Kok Leong approved it.", ["Tan Kok Leong"]),
    ],
)
def test_function_word_veto_spares_the_name_next_to_it(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # JPN Malay given name, then a father's name without "bin".
        ("Noraini Abdullah telah membuat aduan.", ["Noraini Abdullah"]),
        ("Saya Khatijah Azmi dari Bahagian Kewangan.", ["Khatijah Azmi"]),
        # JPN Indian given names.
        ("Thank you for the help, Saravanan Muniandy.", ["Saravanan Muniandy"]),
        ("Last week Rajendran Ganesan resigned from the company.", ["Rajendran Ganesan"]),
        # JPN Western given name before a surname.
        ("Please welcome Emily Lasimbang to the Kota Kinabalu team.", ["Emily Lasimbang"]),
        ("Samuel Lee will present the Q3 numbers.", ["Samuel Lee"]),
        ("The account manager, Jason Lim Kok Leong, will call you.", ["Jason Lim Kok Leong"]),
        # JPN surnames and dialect spellings outside the seed list.
        ("According to Kwek Chee Keong, the flood started at 3am.", ["Kwek Chee Keong"]),
        ("Caller Chew Siew Ling reports the router keeps restarting.", ["Chew Siew Ling"]),
        # An everyday given name is still a name before a surname.
        ("Grace Lim joined the team in March.", ["Grace Lim"]),
        # Lower case after a cue.
        ("ask yusof to bring the hdmi cable", ["yusof"]),
        ("ask ahmad go home first", ["ahmad"]),
        ("email from mei ling masuk semalam", ["mei ling"]),
    ],
)
def test_sourced_vocabulary_corroborates_names(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Tong Sampah penuh, tolong buang.",
        "Ang Pow for the kids is ready.",
        "Go Live is planned for next sprint.",
        "Yang Penting kita selamat.",
        "Song Title: Rasa Sayang",
        "Grace Period ends on the 15th.",
        "May Day sale starts at midnight.",
        "Abu Dhabi is three hours behind.",
        "Flight MH72 to Hong Kong departs at 9pm.",
        "Kedai Kopi Ah Kow buka pukul 7 pagi.",
        "Restoran Rahman Maju tutup hari ini.",
        "The Sultan Abdul Samad Building is lit up tonight.",
        "tolong check dengan seng",
    ],
)
def test_everyday_words_among_the_sources_are_not_names(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hong Kong trip approved for Encik Rosli.", ["Rosli"]),
        ("Kedai itu milik Encik Rosli.", ["Rosli"]),
        ("Lepas pergi kedai, saya jumpa Siti Aminah.", ["Siti Aminah"]),
        ("Building access for Siti Aminah is approved.", ["Siti Aminah"]),
    ],
)
def test_new_vetoes_spare_a_name_next_to_them(my, text, expected):
    assert persons(my, text) == expected


def test_sourced_vocabulary_membership():
    from tapisan.analyzer.recognizers import person

    assert len(person.JPN_MALAY_GIVEN) == 211
    assert len(person.JPN_INDIAN_GIVEN) == 93
    assert len(person.JPN_CHINESE_SYLLABLES) == 122
    assert len(person.JPN_WESTERN_GIVEN) == 94
    assert len(person.JPN_CHINESE_SURNAMES) == 155
    assert len(person.SSA_WESTERN_GIVEN) == 200
    assert len(person.DIALECT_SURNAMES) == 52
    for name in ("Noraini", "Zulkifli", "Saravanan", "Letchumy", "Jayden", "Chloe", "Keong", "Kwek", "Chew"):
        assert name in {*person.JPN_MALAY_GIVEN, *person.JPN_INDIAN_GIVEN, *person.JPN_WESTERN_GIVEN,
                        *person.JPN_CHINESE_SYLLABLES, *person.JPN_CHINESE_SURNAMES, *person.DIALECT_SURNAMES}
    for word in ("abu", "shah", "grace", "may"):
        assert word.capitalize() in person.EVERYDAY_NAMES
    for word in ("tong", "song", "go", "yang", "ang", "low"):
        assert word in person.WORD_SURNAMES
    assert {"kedai", "restoran", "syarikat"} <= person.ORG_HEADS
    assert "hong kong" in person.NOT_NAME_PHRASES
    # A connector or an honorific in a source list is not vocabulary.
    assert "Bin" not in person._CHINESE_SYLLABLES and "Puan" not in person._CHINESE_SYLLABLES


@pytest.mark.parametrize(
    "text",
    [
        "Set the ticket to Low Priority and close it.",
        "Nama Syarikat: Maju Jaya Enterprise",
        "Nama Produk: Teh Tarik Segera",
        "Dear Valued Customer, your bill is ready.",
        "Best regards,\nCustomer Service Department",
        "Hi Team, the deployment is tonight.",
        "Hi All, please submit your timesheets.",
        "Dear Parents, the school will close early.",
    ],
)
def test_labels_groups_and_word_surnames_after_a_cue_are_not_names(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Forward it to Low Kim Seng by Friday.", ["Low Kim Seng"]),
        ("I spoke to Chia Sian Chin yesterday.", ["Chia Sian Chin"]),
        ("Hi Team, Siti Aminah will join us today.", ["Siti Aminah"]),
        ("Dear Members, Encik Rosli has resigned.", ["Rosli"]),
        ("Customer Service: Encik Rosli will call you back.", ["Rosli"]),
        ("Nama: Zarina bt Rozita", ["Zarina bt Rozita"]),
    ],
)
def test_group_and_label_vetoes_spare_the_name_next_to_them(my, text, expected):
    assert persons(my, text) == expected


def test_group_words_are_vetoed():
    from tapisan.analyzer.recognizers.person import NOT_NAMES

    for word in ("team", "everyone", "customer", "department", "invoice", "regards", "monday"):
        assert word in NOT_NAMES


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Steven Lim and Jessica Tan joined the call.", ["Steven Lim", "Jessica Tan"]),
        ("Andrew Fernandes signed the contract.", ["Andrew Fernandes"]),
        ("Ketua Unit, Hakim Azmi, akan meluluskan cuti anda.", ["Hakim Azmi"]),
        ("Mangsa dikenali sebagai Nordin Rahman, 34 tahun.", ["Nordin Rahman"]),
        ("The landlord, Loh Kok Wai, agreed to fix the roof.", ["Loh Kok Wai"]),
    ],
)
def test_supplementary_and_deeper_vocabulary(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We stayed in George Town for two nights.",
        "Projek ini dibiayai dengan dana kerajaan.",
        "Jordan and Austin are on the itinerary.",
        "See Tai Lo Building for directions.",
    ],
)
def test_everyday_words_from_the_supplement_are_not_names(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ahli Parlimen Nor Ashari menyuarakan kebimbangan tersebut.", ["Nor Ashari"]),
        ("Ahli Parlimen Putri Latiff turun padang.", ["Putri Latiff"]),
        ("ask john smith and Wei Ling about the claim, Ping Kumar", ["john smith", "Wei Ling", "Ping Kumar"]),
    ],
)
def test_a_known_second_name_must_close_the_run(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Best regards,\nAniq Hamzah\nCustomer Service", ["Aniq Hamzah"]),
        ("Thank you,\nVimala Sivakumar", ["Vimala Sivakumar"]),
        ("Sincerely,\nSoong Jia Hui", ["Soong Jia Hui"]),
        ("Cheers,\nMarshall", ["Marshall"]),
        ("Yang benar,\n\nRosli bin Ismail\nPengurus Besar", ["Rosli bin Ismail"]),
        ("Regards,\nDr. Kavitha Ramasamy", ["Kavitha Ramasamy"]),
    ],
)
def test_signature_after_a_valediction(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Regards,\nFinance Team",
        "Best regards,\nCustomer Service Department",
        "Yang benar,\nPengurusan Syarikat",
        "Thanks,\nMarketing",
        "Regards,\nThe Procurement Team",
        "Terima kasih.\nSila hubungi kami jika ada pertanyaan.",
    ],
)
def test_team_signatures_are_not_names(my, text):
    assert persons(my, text) == []


def test_team_words_veto_only_the_signature_line(my):
    from tapisan.analyzer.recognizers.person import TEAM_WORDS, VALEDICTIONS

    assert {"finance", "support", "pengurusan"} <= TEAM_WORDS
    assert "best regards" in VALEDICTIONS and "yang benar" in VALEDICTIONS
    # A team word elsewhere in the message leaves a real signature alone.
    assert persons(my, "The finance team approved it.\n\nRegards,\nAniq Hamzah") == ["Aniq Hamzah"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Penerima: Nordin Rahman\nNo. Akaun: 1122334455", ["Nordin Rahman"]),
        ("Pemandu: Rashid | No. Kenderaan: WXY 1234", ["Rashid"]),
        ("Saksi 1: Zakaria Abbas\nSaksi 2: Cheah Li Lian", ["Zakaria Abbas", "Cheah Li Lian"]),
        ("Nama Pemohon: Zainab Naim", ["Zainab Naim"]),
        ("Nama Bapa: Salmah bin Tajuddin", ["Salmah bin Tajuddin"]),
        ("Emergency contact: Anna Fernandes (spouse)", ["Anna Fernandes"]),
        ("Requester: Devi Harshini <ext 4412>", ["Devi Harshini"]),
        ("Approved by: Dr Kavitha Ramasamy", ["Kavitha Ramasamy"]),
    ],
)
def test_role_labelled_fields(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Customer: Maju Jaya Sdn Bhd",
        "Approved by: Finance Team",
        "Owner: Billing Service",
        "Assigned to: Backend",
        "Recipient: Jabatan Kastam",
        "Driver: Grab",
    ],
)
def test_role_labels_need_a_person_value(my, text):
    assert persons(my, text) == []


def test_role_label_membership():
    from tapisan.analyzer.recognizers.person import ROLE_LABELS

    for label in ("penerima", "saksi", "beneficiary", "approved by", "emergency contact"):
        assert label in ROLE_LABELS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mr. G. Ravi will chair the safety committee.", ["G. Ravi"]),
        ("Dr. S. Subramaniam reviewed the case.", ["S. Subramaniam"]),
        ("Mr. K. L. Tan has signed.", ["K. L. Tan"]),
        ("CP Datuk M Kumar menghadiri majlis itu.", ["M Kumar"]),
        ("Report prepared by S. Saravanan for the board.", ["S. Saravanan"]),
        ("K. Ramasamy Muniandy dilantik sebagai pengerusi.", ["K. Ramasamy Muniandy"]),
    ],
)
def test_initials_before_a_name(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Section A. Introduction",
        "See Appendix C. Results are attached.",
    ],
)
def test_initials_need_a_known_name_without_a_title(my, text):
    assert persons(my, text) == []


def test_capital_b_with_a_period_is_not_the_bin_connector(my):
    assert persons(my, "Plan B. Review the budget first.") == []
    # The lower-case abbreviation still joins a patronymic, and all caps still work.
    assert persons(my, "Rosli b. Ismail telah hadir.") == ["Rosli b. Ismail"]
    assert persons(my, "ROSLI B. ISMAIL\nNO. 3, JALAN MAWAR") == ["ROSLI B. ISMAIL"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Terima kasih Halim, nanti saya semak semula.", ["Halim"]),
        ("Sorry Maria, I terlepas call u tadi", ["Maria"]),
        ("Mangsa dikenali sebagai Nabil Amin, 34 tahun.", ["Nabil Amin"]),
        ("Seorang lelaki bernama Taib Halim cedera.", ["Taib Halim"]),
        ("Meeting with Chee Keong tomorrow.", ["Chee Keong"]),
        ("Prepared by Nurul Hayati, checked by Sophia Yeoh.", ["Nurul Hayati", "Sophia Yeoh"]),
        ("dah inform ridzuan ke belum?", ["ridzuan"]),
        ("pls pm Zamri for the details", ["Zamri"]),
        ("bro tadi Idris call, dia kata meeting postpone", ["Idris"]),
        ("Rosli kata dia on the way", ["Rosli"]),
    ],
)
def test_more_cues_before_and_after_a_name(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Thank You For Your Order",
        "Sorry For The Delay",
        "Terima Kasih Kerana Membeli",
        "with Microsoft Teams installed",
        "Updated by System",
        "Police said the road was closed.",
        "The bank called twice.",
    ],
)
def test_new_cues_need_a_name_after_them(my, text):
    assert persons(my, text) == []


def test_function_words_veto_only_the_first_word(my):
    from tapisan.analyzer.recognizers.person import FUNCTION_WORDS

    assert {"for", "with", "untuk", "dengan"} <= FUNCTION_WORDS
    assert persons(my, "Thank you for Encik Rosli's help.") == ["Rosli"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ketua Kampung Zaini Rashid mengalu-alukan kedatangan tetamu.", ["Zaini Rashid"]),
        ("Wedding of Allen Ang & Kelvin Phoong, 12 October 2024", ["Allen Ang", "Kelvin Phoong"]),
        ("Hi Support, Encik Rosli cannot log in.", ["Rosli"]),
    ],
)
def test_role_heads_full_partners_and_team_words(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Hi Support, the app keeps crashing.",
        "Hong Leong Islamic Bank branch is closed.",
        "Name: Billing Service\nVersion: 2.1",
        "Wong & Partners acted for the buyer.",
        "Lim & Tan Holdings reported a loss.",
        "Lawyers from Lee & Lim filed the appeal.",
    ],
)
def test_firms_teams_and_named_things_are_not_names(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[10:42] Hamidah: guys esok meeting pukul 9 ya", ["Hamidah"]),
        ("12/03/2024, 10:42 - Kamal Hassan: dah sampai", ["Kamal Hassan"]),
        ("Rosli: ok noted, nanti saya check", ["Rosli"]),
        ("Hi Vivian and Joshua,\n\nPlease review the attached draft.", ["Vivian", "Joshua"]),
        ("Interview panel: Dr Zainab Hashim, Steven Lim and Puan Norliza.", ["Zainab Hashim", "Steven Lim", "Norliza"]),
        ("Pastor Ewon Gubat will lead the service.", ["Ewon Gubat"]),
        ("Guru Besar Encik Rosli merasmikan majlis.", ["Rosli"]),
    ],
)
def test_chat_speakers_coordinated_names_and_compound_titles(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Note: the office is closed on Monday.",
        "Status: Approved",
        "[10:42] System: backup completed",
        "Cikgu Besar sedang bermesyuarat.",
        "Inspektor Polis Daerah akan hadir.",
        "Marks and Spencer opened a new store.",
        "Kuala Lumpur dan Selangor dilanda hujan.",
    ],
)
def test_speaker_and_coordination_need_name_evidence(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nur Aisyah binti Wan Ahmad Faizal hadir.", ["Nur Aisyah binti Wan Ahmad Faizal"]),
        ("Siti Nur Aisyah binti Rosli telah mendaftar.", ["Siti Nur Aisyah binti Rosli"]),
        ("Muhammad Haziq Iskandar bin Rosli lulus ujian.", ["Muhammad Haziq Iskandar bin Rosli"]),
        ("NUR AISYAH BINTI WAN AHMAD FAIZAL\nNO. 3, JALAN MAWAR", ["NUR AISYAH BINTI WAN AHMAD FAIZAL"]),
        ("Encik Ahmad bin Abdul Rahman hadir.", ["Ahmad bin Abdul Rahman"]),
    ],
)
def test_long_patronymics(my, text, expected):
    assert persons(my, text) == expected


def test_long_patronymic_stops_at_lower_case_and_places(my):
    assert persons(my, "Ahmad bin Ali dan Siti binti Abu hadir.") == ["Ahmad bin Ali", "Siti binti Abu"]
    assert persons(my, "Kampung Baru Ahmad bin Ali is a village.") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lim Wei-Ming submitted the form.", ["Lim Wei-Ming"]),
        ("Puan Nor'ain Ja'afar akan hadir.", ["Nor'ain Ja'afar"]),
        ("Encik Mohd. Faizal bin Ismail telah hadir.", ["Mohd. Faizal bin Ismail"]),
        ("Md Nor bin Hassan menghantar borang.", ["Md Nor bin Hassan"]),
        ("Datuk Seri Panglima Abdul Gani Patail hadir.", ["Abdul Gani Patail"]),
        ("Datuk Patinggi Abang Abdul Rahman Zohari merasmikan majlis.", ["Abang Abdul Rahman Zohari"]),
    ],
)
def test_apostrophes_hyphens_abbreviations_and_state_titles(my, text, expected):
    assert persons(my, text) == expected


def test_possessive_is_not_part_of_the_name(my):
    assert persons(my, "Thanks Ahmad's team for the help.") == ["Ahmad"]
    assert persons(my, "Encik Rosli's car is outside.") == ["Rosli"]


def test_prefix_and_state_title_membership():
    from tapisan.analyzer.recognizers.person import NAME_PREFIXES, RANK_TITLES

    assert {"Md", "Abang", "Mohd", "Siti"} <= set(NAME_PREFIXES)
    assert {"Datuk Seri Panglima", "Datuk Patinggi", "Datuk Amar"} <= set(RANK_TITLES)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Karpal Singh was a lawyer.", ["Karpal Singh"]),
        ("Gobind Singh Deo spoke at the forum.", ["Gobind Singh Deo"]),
        ("Manjeet Kaur called about the claim.", ["Manjeet Kaur"]),
        ("Semalam Jagdeep Singh datang.", ["Jagdeep Singh"]),
        ("Kindly send the invoice to Keshvinder Singh at the Ipoh office.", ["Keshvinder Singh"]),
    ],
)
def test_singh_and_kaur_close_a_sikh_name(my, text, expected):
    assert persons(my, text) == expected


def test_singh_after_a_cue_word_is_not_swallowed(my):
    assert persons(my, "Thanks Singh, noted.") == ["Singh"]
    assert persons(my, "The Singh family moved to Ipoh.") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("kak siti dah balik", ["siti"]),
        ("encik ahmad tolong check", ["ahmad"]),
        ("cikgu rosli kata esok cuti", ["rosli"]),
        ("dr. kavitha on leave today", ["kavitha"]),
        ("i miss aisyah so much", ["aisyah"]),
    ],
)
def test_lower_case_address_is_a_cue(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize("text", ["kak tolong ambil borang", "encik boleh tunggu sekejap", "i miss the old office"])
def test_lower_case_address_needs_a_known_name(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SITI AMINAH\nNO. 12, JALAN SETIA 3", ["SITI AMINAH"]),
        ("PENERIMA: ENCIK ROSLAN", ["ROSLAN"]),
        ("NAMA: PUAN SITI AMINAH BINTI ALI", ["SITI AMINAH BINTI ALI"]),
        ("ROSLI ISMAIL | 880412-10-5531 | KLANG", ["ROSLI ISMAIL"]),
        ("ATTENDEES: STEVEN LIM, KARPAL SINGH", ["STEVEN LIM", "KARPAL SINGH"]),
        ("PLEASE NOTE THAT SITI AMINAH WILL ATTEND", ["SITI AMINAH"]),
        ("DR. KAVITHA RAMASAMY WILL ATTEND", ["KAVITHA RAMASAMY"]),
        ("TAN SRI MUHYIDDIN YASSIN", ["MUHYIDDIN YASSIN"]),
    ],
)
def test_all_caps_names(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "TUAN RUMAH",
        "URGENT: CALL ROSLI NOW",
        "ANNUAL GENERAL MEETING",
        "NO. 5, JALAN AHMAD IBRAHIM, 81200 JOHOR BAHRU",
        "HOSPITAL SULTANAH AMINAH",
        "SYARIKAT ROSLI TRADING SDN BHD",
        "UNIVERSITI TUNKU ABDUL RAHMAN",
        "TERMS AND CONDITIONS APPLY",
    ],
)
def test_all_caps_places_orgs_and_headings_are_not_names(my, text):
    assert persons(my, text) == []


def test_trie_alternation_matches_exactly_the_words():
    import re

    from tapisan.analyzer.recognizers.person import _alternation

    words = ["Tan", "Tang", "Ng", "Ngwe", "Lim", "Li"]
    pattern = re.compile(rf"{_alternation(words)}\b")
    for word in words:
        assert pattern.fullmatch(word)
    assert pattern.match("Tangkak") is None
    assert pattern.match("Ngwe Kok").group() == "Ngwe"
    assert pattern.fullmatch("Lin") is None


def test_word_lists_hold_every_word_separately():
    """Guards against literals gluing two words together ("regardsteam")."""
    from tapisan.analyzer.recognizers import person

    for word in ("invoice", "regards", "team", "service", "melaka", "dear", "madam"):
        assert word in person.NOT_NAMES
    for word in ("itu", "i", "those", "for", "oleh", "dengan", "atas"):
        assert word in person.FUNCTION_WORDS
    for word in ("support", "operations", "procurement", "pelanggan", "system", "bot"):
        assert word in person.TEAM_WORDS
    for words in (person.NOT_NAMES, person.FUNCTION_WORDS, person.TEAM_WORDS, person.WORD_SURNAMES,
                  person.PLACE_SUFFIXES, person.ORG_HEADS, person.STREET_WORDS):
        assert all(" " not in word and word == word.lower() for word in words)
    for words in (person.PLACE_WORDS, person.ORG_WORDS, person.CONNECTORS, person.ROLE_LABELS,
                  person.VALEDICTIONS, person.LOWER_ADDRESS_CUES, person.REPORTING_VERBS):
        assert all(word == word.strip().lower() and "  " not in word for word in words)


@pytest.mark.parametrize(
    "text",
    [
        "[14:03] Warning: disk usage on db-01 is at 91%",
        "[INFO] Server: listening on port 8080",
        "[WARN] Scheduler: job nightly-report is late",
        "[08:15:02] Info: worker pool resized to 8",
        "[2024-03-11 09:14] Update: version 2.3.1 deployed",
        "12/03/2024, 10:42 - Notification: your backup completed",
        "[2026-11-22 10:01:13] WARN scheduler: queue drained at 11:00",
        "[db-01] Connection reset by peer",
        "12/11/2026, 3:04 pm - Deployment: finished with exit code 0",
        "[14:03] Server: listening on port 8080",
        "[10:15] Gateway: route table refreshed",
        "[10:17] Build: artefact 1.2.0 uploaded",
        "[10:20] SSH: handshake failed after 30s",
        "[10:09] uat: suite passed, 0 failures",
        "[14:03] Database: connection established",
        "[14:03] Redis: connection established",
        "[14:03] Kubernetes: pod scheduled on node-2",
        "[v1.02] Database: connected",
        "[INFO 10:42] Cache: connected",
        "[build 12:34 completed] Router: online",
        "[14:03] Builder: retrying request",
        "[14:03] Kernel: retrying request",
        "[14:03] Mysql: retrying request",
        "[14:03] Orchestrator: retrying request",
        "[18:30] Makluman: sistem akan ditutup untuk penyelenggaraan",
        "[02:10] Critical Alert: replica lag exceeds threshold",
    ],
)
def test_a_log_line_has_no_chat_speaker(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[10:42] Hamidah: dah sampai ke?", ["Hamidah"]),
        ("[10:43] Kumaresh Velappan: belum, jalan jem", ["Kumaresh Velappan"]),
        ("12/03/2024, 10:42 - Rosli: meeting dibatalkan", ["Rosli"]),
        ("Zainab: jangan lupa bawa IC esok", ["Zainab"]),
        ("[10:00] Anushka: dah sampai ke?", ["Anushka"]),
        ("[13:21] Avani: dah sampai ke?", ["Avani"]),
        ("01/01/2026, 7:00 pm - Abhinav: dah makan?", ["Abhinav"]),
        ("04/04/2026, 10:39 am - Amrita: dah makan?", ["Amrita"]),
        ("[10:42] [11:43] Anushka: forwarded twice", ["Anushka"]),
        ("12/11/2026, 3:04\u202fpm - Abhinav: ok", ["Abhinav"]),
        ("12/11/2026, 3:04 pm \u2013 Aanchal: ok", ["Aanchal"]),
        ("[24/11/2026,\u202f14:03] Anushka: please review the change", ["Anushka"]),
        ("[24\u201311\u20132026 14:03] Avani: ok", ["Avani"]),
        ("[2:03 p.m.] Amrita: ok", ["Amrita"]),
        ("[2026-11-24T14:03:25] Abhinav: ok", ["Abhinav"]),
        ("[24 Nov 2026, 14:03] Aanchal: ok", ["Aanchal"]),
        ("[24 Mei 2026, 14:03] Apoorva: ok", ["Apoorva"]),
        ("[24 november 2026, 14:03] Anushka: ok", ["Anushka"]),
        ("[24 NOVEMBER 2026, 14:03] Avani: ok", ["Avani"]),
        ("[14:03] Anushka:\u00a0hello", ["Anushka"]),
        ("> [14:03] Apoorva: quoted message", ["Apoorva"]),
        ("[14:03] Ruby: ok", ["Ruby"]),
        ("[14:03] Alexander: ok", ["Alexander"]),
    ],
)
def test_a_chat_speaker_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Best regards,\nTalent Acquisition",
        "Terima kasih.\n\nPengurus Besar",
        "Salam hormat,\nPentadbir Sistem",
        "Thank you,\nPayroll Unit",
        "Yang benar,\nKetua Pegawai Eksekutif",
        "Kind regards,\nProcurement Officer",
    ],
)
def test_a_team_or_job_title_under_a_valediction_is_not_a_signature(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Best regards,\nKumaresh Velappan", ["Kumaresh Velappan"]),
        ("Terima kasih,\nNurul Ain Zakaria", ["Nurul Ain Zakaria"]),
        ("Kind regards,\nJessica Wong\nHR Executive", ["Jessica Wong"]),
    ],
)
def test_a_personal_signature_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Assigned to: Backend Squad",
        "Updated by: Data Migration",
        "Created by: Import Script",
        "Approved by: Credit Committee",
        "Owner: Data Engineering",
        "Assignee: Platform Squad",
    ],
)
def test_a_team_or_process_in_a_role_field_is_not_a_person(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Penerima: Kumaresh Velappan", ["Kumaresh Velappan"]),
        ("Assigned to: Kelvin Ong", ["Kelvin Ong"]),
        ("Saksi 1: Thinesh Muniandy", ["Thinesh Muniandy"]),
    ],
)
def test_a_person_in_a_role_field_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Tolong bagitau Aunty Cleaner bilik meeting tingkat 3 kotor.",
        "Makcik Kantin kata nasi lemak dah habis.",
        "Cikgu Disiplin panggil semua pengawas ke bilik guru.",
        "Yang Berhormat Menteri akan merasmikan majlis pada pukul 10 pagi.",
        "Tuan Pengerusi, saya mohon mencadangkan usul ini diterima.",
        "Abang Grab dah sampai bawah, siapa order?",
        "Pakcik Guard tak bagi masuk sebab tak ada pas pelawat.",
        "Encik Driver, tolong berhenti di depan.",
    ],
)
def test_a_form_of_address_before_a_job_names_the_role(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Uncle Muthu tak bagi parking situ.", ["Muthu"]),
        ("Cikgu Rohani bagi kerja rumah banyak sangat.", ["Rohani"]),
        ("Tuan Pengerusi, Encik Halim Saad, membuka mesyuarat.", ["Halim Saad"]),
        ("Abang Azlan tunggu kat lobi.", ["Abang Azlan"]),
    ],
)
def test_a_form_of_address_before_a_name_still_gives_the_name(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We should port the numerical code to Julia for speed.",
        "Convert the sensor reading from Celsius to Kelvin before saving.",
        "We migrated from Travis to GitHub Actions last year.",
        "We are moving the queue from Cassandra to ScyllaDB.",
        "Rewrite the parser from Python to Julia next sprint.",
    ],
)
def test_a_name_shaped_tool_or_unit_after_to_or_from_is_not_a_person(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Please send the draft to Julia before Friday.", ["Julia"]),
        ("Forward the invoice from Travis to Kelvin for approval.", ["Travis", "Kelvin"]),
        ("The file came from Kelvin this morning.", ["Kelvin"]),
        ("I spoke with Cassandra about the leave application.", ["Cassandra"]),
    ],
)
def test_a_person_after_to_or_from_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Selepas Asar, kita baca Surah Yasin beramai-ramai di surau.",
        "Anak saya ada Kelas Fardu Ain petang ni, kena ambil awal.",
        "Penerima Sumbangan Tunai Rahmah boleh semak status secara dalam talian.",
        "Program Bantuan Rakyat Hidayah dibuka kepada semua.",
        "Monorail Sultan Ismail tutup sementara hujung minggu ni.",
        "Ustaz ajar Surah Maryam dan Surah Yusuf hari ni.",
    ],
)
def test_a_known_name_inside_a_religious_or_programme_term_is_not_a_father_name(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Semalam saya jumpa Khatijah Azmi di pejabat pos.", ["Khatijah Azmi"]),
        ("Borang ini disemak oleh Haslinda Omar.", ["Haslinda Omar"]),
        ("Rekod pelajar Syafiqah Ismail sudah dikemas kini.", ["Syafiqah Ismail"]),
    ],
)
def test_a_father_name_after_an_unlisted_given_name_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Gong Xi Fa Cai everyone! Office reopens on Monday.",
        "Yee Sang lunch on the 5th day of CNY, everyone welcome.",
        "Jom Yam Seng! Table 8 untuk annual dinner belum penuh lagi.",
        "Tai Chi class every Saturday morning at the rooftop garden.",
        "Sarapan pagi Chee Cheong Fun dan Yong Tau Foo.",
        "Order Wan Tan Mee satu, tak nak pedas.",
        "Kepada Saudara Mara dan Sahabat Handai, dijemput hadir.",
        "Flight to Ho Chi Minh City departs at 7.40 am.",
    ],
)
def test_a_fixed_phrase_made_of_name_words_is_not_a_person(my, text):
    assert persons(my, text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Gong Xi Fa Cai from Yap Kok Leong and family!", ["Yap Kok Leong"]),
        ("Yee Sang lunch organised by Cheng Siew Lan.", ["Cheng Siew Lan"]),
        ("Cheng Beng Huat will attend.", ["Cheng Beng Huat"]),
    ],
)
def test_a_name_beside_or_running_past_a_fixed_phrase_is_still_found(my, text, expected):
    assert persons(my, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Bangunan Sultan Abdul Samad ditutup untuk kerja-kerja pemuliharaan.",
        "Dinner kat Kelab Sultan Abdul Aziz malam ni.",
        "Jumpa kat Kasturi Walk dekat Pasar Seni lepas kerja.",
        "Puteri Harbour ferry terminal ada parking berbayar.",
        "Meeting kat Tun Razak Exchange pukul 2.",
        "Biasiswa Yayasan Tunku Abdul Rahman dibuka sekarang.",
        "Turun monorail Raja Chulan, jalan kaki lima minit ke office.",
        "Sender: Shopee Express",
        "Delivered to: Guard House",
        "Penerima: Rumah Anak Yatim Darul Ehsan",
    ],
)
def test_a_place_or_company_named_after_a_person_is_not_a_person(my, text):
    assert persons(my, text) == []


def test_a_person_beside_a_place_named_after_one_is_still_found(my):
    text = "Saya jumpa Encik Ismail di Bangunan Sultan Ibrahim."
    assert persons(my, text) == ["Ismail"]


@pytest.mark.parametrize(
    "text",
    [
        "Doktor cakap ada masalah dengan rahim, kena MC dua hari.",
        "bantuan untuk sara hidup dah masuk",
        "malam ni ada bacaan dengan yasin sekali",
    ],
)
def test_a_name_that_is_a_malay_word_is_not_read_in_lower_case(my, text):
    assert persons(my, text) == []


# --------------------------------------------------------------------------- #
# Closed classes added in 1.4.5: every entry is exercised, so an edit to a list
# is a test change too.
# --------------------------------------------------------------------------- #
def _capitalised(word: str) -> str:
    return word.upper() if len(word) <= 2 else word[0].upper() + word[1:]


@pytest.mark.parametrize("label", _person.ROLE_LABELS)
def test_every_role_label_introduces_a_name(my, label):
    assert persons(my, f"{_capitalised(label)}: Kumaresh Velappan") == ["Kumaresh Velappan"]


@pytest.mark.parametrize("label", _person.ROLE_LABELS)
def test_every_role_label_rejects_a_team(my, label):
    assert persons(my, f"{_capitalised(label)}: Kumaresh Support") == []


@pytest.mark.parametrize("word", sorted(_person.TEAM_WORDS))
def test_every_team_word_makes_a_signature_a_team(my, word):
    assert persons(my, f"Regards,\nKumaresh {_capitalised(word)}") == []


@pytest.mark.parametrize("word", sorted(_person.TEAM_WORDS))
def test_every_team_word_keeps_a_role_field_or_speaker_from_being_a_person(my, word):
    team = _capitalised(word)
    assert f"{team} Velappan" not in persons(my, f"Requested by: {team} Velappan")
    assert persons(my, f"[10:42] Kumaresh {team}: done") == []


@pytest.mark.parametrize("word", sorted(_person.ROLE_NOUNS))
def test_every_role_noun_after_a_form_of_address_names_the_role(my, word):
    assert persons(my, f"Tolong panggil Encik {_capitalised(word)} sekarang.") == []


@pytest.mark.parametrize("surname", sorted(_person.WORD_SURNAMES))
def test_every_word_surname_needs_a_known_given_name(my, surname):
    name = surname.capitalize()
    assert persons(my, f"The {name} Kopi stall is closed today.") == []
    assert persons(my, f"Please cc {name} Wei Ming on the reply.") == [f"{name} Wei Ming"]


def test_no_veto_word_is_a_known_name_word():
    """A veto list that held a name word would silently drop real names."""
    names = _person._KNOWN_NAME_WORDS | _person._PREFIX_WORDS
    for veto in ("TEAM_WORDS", "ROLE_NOUNS", "TERM_HEADS", "LOG_LABELS", "PLACE_SUFFIXES", "ORG_HEADS"):
        assert not set(getattr(_person, veto)) & names, veto
    assert not {w.lower() for w in _person.PLACE_WORDS} & names
    assert not {w.lower() for w in _person.ORG_WORDS} & names
