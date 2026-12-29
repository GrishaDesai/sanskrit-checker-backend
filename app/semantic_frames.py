"""Verb frames: which kind of noun a verb takes, and in which case.

Morphology alone cannot say that पुस्तके पठति is wrong: पुस्तके is a perfectly
good locative. What makes it wrong is knowledge about the words -- a book is
what one *reads*, so beside पठ् it stands in द्वितीया. This file is that
knowledge, kept as data so it can grow without touching the checking code.

A Frame says: for these verb roots, a noun of this class that can only be in one
of these wrong cases is an error, and this is the case it should be in.

Rules for adding to it (they are what keeps the checker from crying wolf):

* A noun belongs to a class only if it can *not* sensibly play another role
  beside that verb. रथ is not a destination (रथेन गच्छति is right), मार्ग is not
  one either. When in doubt, leave the word out: a missed error is a gap, a
  false error is a broken promise.
* A frame is silent unless every possible reading of the noun is a wrong case.
* A frame is silent when any other word could itself be the governed argument.

Nouns are written in Devanagari with their gender and converted to SLP1 once.
"""
from __future__ import annotations

from dataclasses import dataclass

from vidyut.lipi import Scheme, transliterate
from vidyut.prakriya import Linga

P, N, S = Linga.Pum, Linga.Napumsaka, Linga.Stri


def _nouns(*entries: tuple[str, Linga]) -> dict[str, Linga]:
    return {transliterate(deva, Scheme.Devanagari, Scheme.Slp1): linga for deva, linga in entries}


# ---------------------------------------------------------------- noun classes
NOUN_CLASSES: dict[str, dict[str, Linga]] = {
    # Places one goes TO.
    "destination": _nouns(
        ("विद्यालय", P), ("महाविद्यालय", P), ("पाठशाला", S), ("कक्षा", S),
        ("ग्राम", P), ("नगर", N), ("पत्तन", N), ("गृह", N), ("मन्दिर", N),
        ("देवालय", P), ("चिकित्सालय", P), ("पुस्तकालय", P), ("उद्यान", N),
        ("वन", N), ("क्षेत्र", N), ("आश्रम", P), ("विपणि", S), ("आवास", P),
        ("राजधानी", S), ("नगरी", S), ("कार्यालय", P), ("विश्वविद्यालय", P),
    ),
    # Things that are read or written.
    "readable": _nouns(
        ("पुस्तक", N), ("ग्रन्थ", P), ("पत्र", N), ("लेख", P), ("श्लोक", P),
        ("पाठ", P), ("कविता", S), ("कथा", S), ("रामायण", N),
        ("महाभारत", N), ("पुराण", N), ("वेद", P), ("स्तोत्र", N), ("मन्त्र", P),
        ("पाठ्यपुस्तक", N), ("निबन्ध", P), ("वाक्य", N), ("शब्द", P),
    ),
    # Things that are eaten or drunk.
    "edible": _nouns(
        ("फल", N), ("अन्न", N), ("ओदन", P), ("भोजन", N), ("मोदक", P),
        ("अपूप", P), ("रोटिका", S), ("दुग्ध", N), ("जल", N), ("रस", P),
        ("पायस", N), ("शाक", N), ("मधु", N), ("तक्र", N), ("दधि", N),
        ("आम्र", P), ("कदली", S),
    ),
    # Things one gives.
    "gift": _nouns(
        ("ज्ञान", N), ("धन", N), ("पुरस्कार", P), ("दान", N), ("उपहार", P),
        ("वस्त्र", N), ("आशीर्वाद", P), ("वर", P), ("भिक्षा", S), ("विद्या", S),
        ("दुग्ध", N), ("फल", N), ("अन्न", N), ("जल", N), ("पुस्तक", N),
        ("भोजन", N), ("सुवर्ण", N), ("वेतन", N),
    ),
    # People: those who receive, are asked, are taught.
    "person": _nouns(
        ("शिष्य", P), ("बालक", P), ("छात्र", P), ("मित्र", P), ("पुत्र", P),
        ("भक्त", P), ("याचक", P), ("ब्राह्मण", P), ("सेवक", P), ("बालिका", S),
        ("कन्या", S), ("प्रजा", S), ("गुरु", P), ("अध्यापक", P), ("विद्यार्थिन्", P),
        ("पथिक", P), ("अतिथि", P), ("दरिद्र", P), ("छात्रा", S), ("शिक्षक", P),
    ),
    # Beings one bows to.
    "venerable": _nouns(
        ("गुरु", P), ("राम", P), ("देव", P), ("मातृ", S), ("पितृ", P),
        ("शिव", P), ("विष्णु", P), ("कृष्ण", P), ("गणेश", P), ("भगवत्", P),
        ("ईश्वर", P), ("हनुमत्", P), ("आचार्य", P), ("देवी", S), ("सरस्वती", S),
    ),
    # Bodies of water one bathes in.
    "waterbody": _nouns(
        ("नदी", S), ("सरोवर", N), ("तडाग", P), ("सागर", P), ("गङ्गा", S),
        ("यमुना", S), ("कूप", P), ("सरस्", N),
    ),
}


@dataclass(frozen=True)
class Frame:
    name: str
    roots: frozenset[str]               # exact SLP1 dhātu names, e.g. "paW"
    lemmas: frozenset[str]              # Devanagari lemmas of prefixed verbs the verb analysis lacks
    noun_class: str                     # key of NOUN_CLASSES
    wrong: frozenset[str]               # Vibhakti names this noun cannot take beside the verb
    fix: str                            # Vibhakti name the noun should be in
    title: str
    desc: str                           # {verb} {noun} {found} {fix}
    sutra: str
    extra_ok: frozenset[str] = frozenset()   # cases other words may legitimately stand in
    partner_class: str | None = None    # a noun of this class must also be present
    partner_any: bool = True            # (reserved) partner may be in any case
    voice: str = "kartari"              # "kartari" (active) or "karmani" (passive)


def _f(*names: str) -> frozenset[str]:
    return frozenset(names)


GO = _f("gam", "yA", "vraj")

FRAMES: tuple[Frame, ...] = (
    Frame(
        name="destination", roots=GO, lemmas=_f(), noun_class="destination",
        wrong=_f("Trtiya"), fix="Dvitiya",
        title="Destination Case Error (गन्तव्य-कर्म-विभक्ति-दोषः)",
        desc="A verb of going ('{verb}') takes the place it goes to in Dvitiyā (or Caturthī) vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="गत्यर्थकर्मणि द्वितीयाचतुर्थ्यौ चेष्टायामनध्वनि (२.३.१२)",
    ),
    Frame(
        name="read-write", roots=_f("paW", "liK"), lemmas=_f(), noun_class="readable",
        wrong=_f("Trtiya", "Sasthi", "Saptami", "Caturthi"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="'{verb}' takes what is read or written as its object, in Dvitiyā vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणि द्वितीया (२.३.२)",
        extra_ok=_f("Trtiya"),
    ),
    Frame(
        name="eat-drink", roots=_f("KAd", "aS", "pA", "Bakz"), lemmas=_f(), noun_class="edible",
        wrong=_f("Trtiya", "Sasthi", "Saptami", "Caturthi"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="'{verb}' takes what is eaten or drunk as its object, in Dvitiyā vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणि द्वितीया (२.३.२)",
        extra_ok=_f("Trtiya"),
    ),
    Frame(
        name="give-recipient", roots=_f("dA", "yacC"), lemmas=_f(), noun_class="person",
        wrong=_f("Dvitiya", "Trtiya", "Sasthi", "Panchami", "Saptami"), fix="Caturthi",
        title="Sampradāna Case Error (सम्प्रदान-विभक्ति-दोषः)",
        desc="'{verb}' puts the one who receives in Caturthī vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणा यमभिप्रेति स सम्प्रदानम् (१.४.३२) / चतुर्थी सम्प्रदाने (२.३.१३)",
        partner_class="gift", extra_ok=_f("Dvitiya"),
    ),
    Frame(
        name="give-thing-alone", roots=_f("dA", "yacC"), lemmas=_f(), noun_class="gift",
        wrong=_f("Sasthi"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="'{verb}' takes what is given as its object, in Dvitiyā vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणि द्वितीया (२.३.२)",
    ),
    Frame(
        name="give-thing-to-recipient", roots=_f("dA", "yacC"), lemmas=_f(), noun_class="gift",
        wrong=_f("Caturthi"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="With a recipient named, what is given is the object of '{verb}', in Dvitiyā vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणि द्वितीया (२.३.२)",
        partner_class="person",
    ),
    Frame(
        name="ask", roots=_f("pracC"), lemmas=_f(), noun_class="person",
        wrong=_f("Trtiya", "Caturthi", "Saptami"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="'{verb}' puts the one who is asked in Dvitiyā vibhakti (गुरुं प्रश्नं पृच्छति), but '{noun}' is in {found} vibhakti.",
        sutra="अकथितं च (१.४.५१) / कर्मणि द्वितीया (२.३.२)",
        extra_ok=_f("Dvitiya"),
    ),
    Frame(
        name="bow", roots=_f("nam"), lemmas=_f("प्रणम्", "अभिनम्"), noun_class="venerable",
        wrong=_f("Sasthi", "Trtiya", "Saptami", "Panchami"), fix="Dvitiya",
        title="Karma Case Error (कर्म-विभक्ति-दोषः)",
        desc="One bows to someone in Dvitiyā (or Caturthī) vibhakti, but '{noun}' is in {found} vibhakti.",
        sutra="कर्मणि द्वितीया (२.३.२) / नमःस्वस्तिस्वाहास्वधालंवषड्योगाच्च (२.३.१६)",
    ),
    Frame(
        name="bathe", roots=_f("snA"), lemmas=_f(), noun_class="waterbody",
        wrong=_f("Dvitiya", "Sasthi"), fix="Saptami",
        title="Adhikaraṇa Case Error (अधिकरण-विभक्ति-दोषः)",
        desc="One bathes *in* a river or pond: the place of bathing is Saptamī (नद्यां स्नाति), but '{noun}' is in {found} vibhakti.",
        sutra="सप्तम्यधिकरणे च (२.३.३६)",
        extra_ok=_f("Trtiya"),
    ),
)


# ------------------------------------------------------------------ gender fix
# vidyut's Kosha lists some everyday nouns under the wrong gender -- पुस्तक,
# जल, गृह and विद्यालय as masculine only, though all four are neuter -- and the
# checker trusts that list when it decides whether पुस्तकं can be a nominative
# object or a masculine accusative. The genders below are what the words
# really are. They are built from the noun classes above (each noun is listed
# once with its true gender) plus the extra words here.
_EXTRA_GENDERS: dict[str, Linga] = _nouns(
    ("महिला", S), ("नारी", S), ("मातृ", S), ("पुत्री", S), ("सखी", S),
    ("लेखनी", S), ("छवि", S), ("शाला", S), ("पुष्पिका", S),
    ("कमल", N), ("वस्त्र", N), ("पुष्प", N), ("पुस्तक", N), ("कुसुम", N),
    ("मुख", N), ("नेत्र", N), ("हस्त", P), ("पाद", P), ("वृक्ष", P),
)


def _build_gender_fix() -> dict[str, frozenset[Linga]]:
    merged: dict[str, set[Linga]] = {}
    for table in list(NOUN_CLASSES.values()) + [_EXTRA_GENDERS]:
        for stem, linga in table.items():
            merged.setdefault(stem, set()).add(linga)
    return {stem: frozenset(lingas) for stem, lingas in merged.items()}


GENDER_FIX: dict[str, frozenset[Linga]] = _build_gender_fix()


# ------------------------------------------------------------------- adjectives
# Words that modify a noun and so must agree with it in gender, number and case
# (सुन्दरी बालिका, not सुन्दरः बालिका). Each entry is the stem, its feminine stem(s)
# and the three singular nominatives (masculine, feminine, neuter) as a
# self-check: vidyut derives each form, and an adjective whose derived forms
# do not match what is written here is left out entirely rather than trusted.
# The Kosha cannot say which words are adjectives, so the list is curated.
# Keep to words that are only adjectives; a word that is also a common noun
# (गुरु) does not belong.
_ADJ_ROWS: tuple[tuple[str, tuple[str, ...], str, str, str], ...] = (
    ("सुन्दर", ("सुन्दरी", "सुन्दरा"), "सुन्दरः", "सुन्दरी", "सुन्दरम्"),
    ("वीर", ("वीरा",), "वीरः", "वीरा", "वीरम्"),
    ("उत्तम", ("उत्तमा",), "उत्तमः", "उत्तमा", "उत्तमम्"),
    ("नील", ("नीला", "नीली"), "नीलः", "नीला", "नीलम्"),
    ("रक्त", ("रक्ता",), "रक्तः", "रक्ता", "रक्तम्"),
    ("मधुर", ("मधुरा",), "मधुरः", "मधुरा", "मधुरम्"),
    ("दीर्घ", ("दीर्घा",), "दीर्घः", "दीर्घा", "दीर्घम्"),
    ("अल्प", ("अल्पा",), "अल्पः", "अल्पा", "अल्पम्"),
    ("मनोहर", ("मनोहरा",), "मनोहरः", "मनोहरा", "मनोहरम्"),
    ("पवित्र", ("पवित्रा",), "पवित्रः", "पवित्रा", "पवित्रम्"),
    ("कृष्ण", ("कृष्णा",), "कृष्णः", "कृष्णा", "कृष्णम्"),
    ("शुभ्र", ("शुभ्रा",), "शुभ्रः", "शुभ्रा", "शुभ्रम्"),
    ("वृद्ध", ("वृद्धा",), "वृद्धः", "वृद्धा", "वृद्धम्"),
    ("रम्य", ("रम्या",), "रम्यः", "रम्या", "रम्यम्"),
    ("चञ्चल", ("चञ्चला",), "चञ्चलः", "चञ्चला", "चञ्चलम्"),
    ("श्रेष्ठ", ("श्रेष्ठा",), "श्रेष्ठः", "श्रेष्ठा", "श्रेष्ठम्"),
    ("प्रिय", ("प्रिया",), "प्रियः", "प्रिया", "प्रियम्"),
    ("धीर", ("धीरा",), "धीरः", "धीरा", "धीरम्"),
    ("शान्त", ("शान्ता",), "शान्तः", "शान्ता", "शान्तम्"),
    ("कोमल", ("कोमला",), "कोमलः", "कोमला", "कोमलम्"),
    ("कठोर", ("कठोरा",), "कठोरः", "कठोरा", "कठोरम्"),
    ("नव", ("नवा",), "नवः", "नवा", "नवम्"),
    ("शुद्ध", ("शुद्धा",), "शुद्धः", "शुद्धा", "शुद्धम्"),
    ("स्वच्छ", ("स्वच्छा",), "स्वच्छः", "स्वच्छा", "स्वच्छम्"),
    ("विशाल", ("विशाला",), "विशालः", "विशाला", "विशालम्"),
    ("उच्च", ("उच्चा",), "उच्चः", "उच्चा", "उच्चम्"),
    ("तीक्ष्ण", ("तीक्ष्णा",), "तीक्ष्णः", "तीक्ष्णा", "तीक्ष्णम्"),
    ("चतुर", ("चतुरा",), "चतुरः", "चतुरा", "चतुरम्"),
    ("निपुण", ("निपुणा",), "निपुणः", "निपुणा", "निपुणम्"),
    ("कुशल", ("कुशला",), "कुशलः", "कुशला", "कुशलम्"),
    ("सरल", ("सरला",), "सरलः", "सरला", "सरलम्"),
    ("दुर्बल", ("दुर्बला",), "दुर्बलः", "दुर्बला", "दुर्बलम्"),
    ("महत्", ("महती",), "महान्", "महती", "महत्"),
    ("बुद्धिमत्", ("बुद्धिमती",), "बुद्धिमान्", "बुद्धिमती", "बुद्धिमत्"),
    ("श्रीमत्", ("श्रीमती",), "श्रीमान्", "श्रीमती", "श्रीमत्"),
    ("बलवत्", ("बलवती",), "बलवान्", "बलवती", "बलवत्"),
    ("गुणवत्", ("गुणवती",), "गुणवान्", "गुणवती", "गुणवत्"),
    ("धनवत्", ("धनवती",), "धनवान्", "धनवती", "धनवत्"),
    ("विद्वस्", ("विदुषी",), "विद्वान्", "विदुषी", "विद्वत्"),
    ("लघु", ("लघ्वी",), "लघुः", "लघ्वी", "लघु"),
    ("बहु", ("बह्वी",), "बहुः", "बह्वी", "बहु"),
    ("मृदु", ("मृद्वी",), "मृदुः", "मृद्वी", "मृदु"),
    ("सुखिन्", ("सुखिनी",), "सुखी", "सुखिनी", "सुखि"),
    ("मेधाविन्", ("मेधाविनी",), "मेधावी", "मेधाविनी", "मेधावि"),
    ("गुणिन्", ("गुणिनी",), "गुणी", "गुणिनी", "गुणि"),
)


# Adjectives in -मत् / -वत् and महत्: vidyut cannot derive these from a bare stem,
# so their nominative and accusative are written out. (stem in SLP1 without the
# final -at, then the endings per gender/number.) Other cases are not modelled;
# a form outside this table is simply not checked.
MATUP_ADJECTIVES: tuple[str, ...] = tuple(
    transliterate(w, Scheme.Devanagari, Scheme.Slp1)[:-2]
    for w in ("बुद्धिमत्", "श्रीमत्", "बलवत्", "गुणवत्", "धनवत्", "भाग्यवत्", "विद्यावत्", "शीलवत्")
)
# (linga, vibhakti, vacana) -> ending after the base, for -mat/-vat words.
MATUP_ENDINGS: dict[tuple[str, str, str], str] = {
    ("Pum", "Prathama", "Eka"): "An", ("Pum", "Prathama", "Dvi"): "antO", ("Pum", "Prathama", "Bahu"): "antaH",
    ("Pum", "Dvitiya", "Eka"): "antam", ("Pum", "Dvitiya", "Dvi"): "antO", ("Pum", "Dvitiya", "Bahu"): "ataH",
    ("Stri", "Prathama", "Eka"): "atI", ("Stri", "Prathama", "Dvi"): "atyO", ("Stri", "Prathama", "Bahu"): "atyaH",
    ("Stri", "Dvitiya", "Eka"): "atIm", ("Stri", "Dvitiya", "Dvi"): "atyO", ("Stri", "Dvitiya", "Bahu"): "atIH",
    ("Napumsaka", "Prathama", "Eka"): "at", ("Napumsaka", "Prathama", "Dvi"): "antI", ("Napumsaka", "Prathama", "Bahu"): "anti",
    ("Napumsaka", "Dvitiya", "Eka"): "at", ("Napumsaka", "Dvitiya", "Dvi"): "antI", ("Napumsaka", "Dvitiya", "Bahu"): "anti",
}
# महत्: the same, with the long-ā grade in the strong forms.
MAHAT_ENDINGS: dict[tuple[str, str, str], str] = {
    ("Pum", "Prathama", "Eka"): "An", ("Pum", "Prathama", "Dvi"): "AntO", ("Pum", "Prathama", "Bahu"): "AntaH",
    ("Pum", "Dvitiya", "Eka"): "Antam", ("Pum", "Dvitiya", "Dvi"): "AntO", ("Pum", "Dvitiya", "Bahu"): "ataH",
    ("Stri", "Prathama", "Eka"): "atI", ("Stri", "Prathama", "Dvi"): "atyO", ("Stri", "Prathama", "Bahu"): "atyaH",
    ("Stri", "Dvitiya", "Eka"): "atIm", ("Stri", "Dvitiya", "Dvi"): "atyO", ("Stri", "Dvitiya", "Bahu"): "atIH",
    ("Napumsaka", "Prathama", "Eka"): "at", ("Napumsaka", "Prathama", "Dvi"): "atI", ("Napumsaka", "Prathama", "Bahu"): "Anti",
    ("Napumsaka", "Dvitiya", "Eka"): "at", ("Napumsaka", "Dvitiya", "Dvi"): "atI", ("Napumsaka", "Dvitiya", "Bahu"): "Anti",
}

# तद् / एतद् / इदम् / किम् / यद् in the nominative: they agree with the noun they
# stand beside. (linga, vacana) -> printed form (SLP1).
DEMONSTRATIVE_PRATHAMA: dict[str, dict[tuple[str, str], str]] = {
    "tad": {("Pum", "Eka"): "saH", ("Stri", "Eka"): "sA", ("Napumsaka", "Eka"): "tat"},
    "etad": {("Pum", "Eka"): "ezaH", ("Stri", "Eka"): "ezA", ("Napumsaka", "Eka"): "etat"},
    "idam": {("Pum", "Eka"): "ayam", ("Stri", "Eka"): "iyam", ("Napumsaka", "Eka"): "idam"},
}
# Only the singular. The plural and dual of these pronouns are spelled like
# many other words (ते, तौ), and the relative यद् (यः ... सः) refers to a noun
# that may stand a whole clause away, so neither says anything by adjacency.


# ------------------------------------------------------------ more classes/frames
# Names of people. Added to the "person" class so that, like any person, they
# take the recipient's case beside दा and the agent's case in a passive.
NOUN_CLASSES["person"].update(_nouns(
    ("राम", P), ("सीता", S), ("कृष्ण", P), ("लक्ष्मण", P), ("हरि", P), ("रमा", S),
    ("उमा", S), ("गीता", S), ("मोहन", P), ("अर्जुन", P), ("भीम", P), ("राधा", S),
    ("सुरेश", P), ("महेश", P), ("गणेश", P), ("शिव", P),
))
# Places where something is done (not necessarily gone to).
NOUN_CLASSES["location"] = _nouns(
    ("कक्षा", S), ("विद्यालय", P), ("गृह", N), ("उद्यान", N), ("वन", N), ("ग्राम", P),
    ("नगर", N), ("मन्दिर", N), ("पाठशाला", S), ("आश्रम", P), ("पुस्तकालय", P),
    ("क्षेत्र", N), ("आसन", N),
)
# What one strikes with.
NOUN_CLASSES["weapon"] = _nouns(
    ("खड्ग", P), ("शस्त्र", N), ("बाण", P), ("धनुस्", N), ("अस्त्र", N), ("गदा", S),
    ("दण्ड", P), ("शूल", P), ("चक्र", N), ("परशु", P), ("शर", P), ("असि", P),
)
# What is struck or killed.
NOUN_CLASSES["victim"] = _nouns(
    ("रावण", P), ("शत्रु", P), ("राक्षस", P), ("दैत्य", P), ("सर्प", P), ("व्याघ्र", P),
    ("सिंह", P), ("कंस", P), ("मृग", P), ("गज", P), ("असुर", P), ("चोर", P),
)

_PASSIVE_NOTE = "In the passive the agent is Tṛtīyā and the thing is Prathamā."

FRAMES = FRAMES + (
    Frame(
        name="location-of-action", roots=_f("paW", "liK", "krIq", "svap", "nft"), lemmas=_f(),
        noun_class="location",
        wrong=_f("Dvitiya", "Sasthi", "Trtiya", "Panchami"), fix="Saptami",
        title="Adhikaraṇa Case Error (अधिकरण-विभक्ति-दोषः)",
        desc="The place where one reads, writes or plays is Saptamī (कक्षायां पठति), but '{noun}' is in {found} vibhakti.",
        sutra="सप्तम्यधिकरणे च (२.३.३६)",
        extra_ok=_f("Dvitiya", "Trtiya"),
    ),
    Frame(
        name="strike-instrument", roots=_f("han"), lemmas=_f(), noun_class="weapon",
        wrong=_f("Dvitiya", "Sasthi", "Saptami", "Caturthi"), fix="Trtiya",
        title="Karaṇa Case Error (करण-विभक्ति-दोषः)",
        desc="What one strikes with is Tṛtīyā (खड्गेन हन्ति), but '{noun}' is in {found} vibhakti.",
        sutra="साधकतमं करणम् (१.४.४२) / कर्तृकरणयोस्तृतीया (२.३.१८)",
        partner_class="victim", extra_ok=_f("Dvitiya"),
    ),
    Frame(
        name="passive-agent-read", roots=_f("paW", "liK"), lemmas=_f(), noun_class="person",
        wrong=_f("Prathama"), fix="Trtiya", voice="karmani",
        title="Passive Agent Case Error (कर्मणि-कर्तृ-विभक्ति-दोषः)",
        desc="'{verb}' is passive (कर्मणि): " + _PASSIVE_NOTE + " But '{noun}' is in {found} vibhakti.",
        sutra="कर्तृकरणयोस्तृतीया (२.३.१८) / अनभिहिते (२.३.१)",
        partner_class="readable",
    ),
    Frame(
        name="passive-agent-eat", roots=_f("KAd", "aS", "pA", "Bakz"), lemmas=_f(), noun_class="person",
        wrong=_f("Prathama"), fix="Trtiya", voice="karmani",
        title="Passive Agent Case Error (कर्मणि-कर्तृ-विभक्ति-दोषः)",
        desc="'{verb}' is passive (कर्मणि): " + _PASSIVE_NOTE + " But '{noun}' is in {found} vibhakti.",
        sutra="कर्तृकरणयोस्तृतीया (२.३.१८) / अनभिहिते (२.३.१)",
        partner_class="edible",
    ),
)

# The genders above were collected before these additions.
GENDER_FIX = _build_gender_fix()


# Nouns that are neuter and nothing else. A masculine ending on one of these
# (वनः, फलः, पुस्तकः) is a valid-looking word in the wrong paradigm, which the
# lexicon happily accepts. Kept to words with no masculine use at all; गृह (a
# masculine plural गृहाः exists) and आलय-compounds are deliberately not here.
STRICT_NEUTER: frozenset[str] = frozenset(
    transliterate(w, Scheme.Devanagari, Scheme.Slp1)
    for w in ("वन", "फल", "पुस्तक", "जल", "पत्र", "नगर", "मन्दिर", "उद्यान", "वस्त्र", "पुष्प",
              "धन", "अन्न", "दुग्ध", "ज्ञान", "नेत्र", "मुख", "कमल", "भोजन", "सुवर्ण", "क्षेत्र")
)

# Spellings that are wrong but that the lexicon accepts or cannot correct on its
# own: (misspelled stem, correct stem), both in Devanagari. Matched on the
# start of a word so that its inflected forms are covered; the corrected word
# must itself be recognised before anything is said.
COMMON_MISSPELLINGS: tuple[tuple[str, str], ...] = (
    ("परिक्षा", "परीक्षा"),
    ("प्रर्थना", "प्रार्थना"),
    ("आर्शीवाद", "आशीर्वाद"),
    ("अध्यन", "अध्ययन"),
    ("ग्यान", "ज्ञान"),
    ("ब्रम्ह", "ब्रह्म"),
    ("उज्जवल", "उज्ज्वल"),
    ("संस्क्रुत", "संस्कृत"),
    ("सिस्य", "शिष्य"),
    ("विध्यार्थ", "विद्यार्थ"),
    ("धर्मात्मक", "धर्मात्मक"),
)
COMMON_MISSPELLINGS = tuple(
    (transliterate(w, Scheme.Devanagari, Scheme.Slp1), transliterate(r, Scheme.Devanagari, Scheme.Slp1))
    for w, r in COMMON_MISSPELLINGS if w != r
)
