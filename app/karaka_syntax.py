"""
Phase 3: Syntactic, Kāraka Dependency, and Samāsa Analysis Engine.

Performs sentence-level grammar checks:
  1. Verb-Argument Government (Kāraka / कारक-नियम):
     - Transitive verbs requiring Karma Kāraka (Dvitiyā) (e.g. भगवान् भक्तान् रक्षति).
     - Upapada vibhaktis (Caturthī for नमः/रुच्/दा, Tṛtīyā for सह/अलम्, Pañcamī for भी/त्रा).
  2. Subject-Verb Agreement (कर्तृ-क्रिया-अन्वय):
     - Puruṣa agreement (अहम् -> पठामि, त्वम् -> पठसि).
     - Vacana agreement (बालकाः -> पठन्ति, बालकौ -> पठतः).
  3. Compound (Samāsa) recognition and structural decomposition.
"""

from dataclasses import dataclass, field
from typing import Optional

from vidyut.lipi import Scheme, transliterate
from vidyut.prakriya import (
    Vyakarana,
    Pratipadika,
    Linga,
    Vibhakti,
    Vacana,
    Purusha,
    Pada,
    Lakara,
    Prayoga,
)

from app.verb_grammar import VerbGrammar
from app.declension import decline
from app.extra_rules import ALL_RULES as EXTRA_RULES
from app.semantic_frames import (
    DEMONSTRATIVE_PRATHAMA, FRAMES, GENDER_FIX, MAHAT_ENDINGS, MATUP_ADJECTIVES,
    MATUP_ENDINGS, NOUN_CLASSES, _ADJ_ROWS,
)

PREFIXED_FRAME_LEMMAS = frozenset(lemma for f in FRAMES for lemma in f.lemmas)


def _pronoun_lookup(table: dict, slp1_word: str):
    """Look up a pronoun by surface form, accepting either spelling of a
    final म्: halant (अहम् -> "aham") or anusvara (अहं -> "ahaM"). Both are
    the same word -- अनुस्वार is simply how final म् is conventionally
    written before a following consonant -- so a table keyed on only one
    spelling would silently misread the other as an unrelated nominal."""
    if slp1_word in table:
        return table[slp1_word]
    if slp1_word.endswith("m"):
        alt = slp1_word[:-1] + "M"
    elif slp1_word.endswith("M"):
        alt = slp1_word[:-1] + "m"
    else:
        alt = None
    return table.get(alt) if alt else None


# कृत् suffixes that form an indeclinable rather than a declinable stem.
AVYAYA_KRT = frozenset({"ktvA", "lyap", "tumun", "tosun", "kasun"})


def _strip_it_markers(krt_name: str) -> str:
    """Drop the anubandha notation from a कृत् name ('tumu~n' -> 'tumun')."""
    return krt_name.replace("~", "").replace("\\", "")


def _starts_new_clause(tok) -> bool:
    """True if this token opens a new clause, so nothing before it is in
    apposition with it. इति closes the quoted/embedded clause it follows and
    is routinely written fused to the next word (इत्यर्थः, इत्येवम्), so the
    marker is matched at the start of the surface rather than only as a
    standalone token."""
    return tok.text_slp1.startswith(("iti", "ity"))


def _is_avyaya_token(tok) -> bool:
    """True if any of this token's readings is an अव्यय (indeclinable).

    An avyaya has no vibhakti at all, so it can never be a कर्ता -- but
    vidyut's Kosha carries unrelated declinable homographs under the same
    surface key, and a spurious Prathama reading of हि or तथा was enough to
    make the subject-finder announce "Subject 'हि'". The `is_avyaya` flag on
    the Kosha prātipadika is vidyut's own answer to this question, the same
    source `SanskritEngine._is_function_word` reads.

    Any avyaya reading disqualifies the token rather than only a best-ranked
    one: a word that *can* be read as a particle is not solid enough ground
    to assert a कर्तृ-क्रिया agreement error against.
    """
    if (getattr(tok, "analysis", None) or "").startswith("Avyaya"):
        return True
    for entry in getattr(tok, "nominal_entries", []):
        pratipadika_entry = getattr(entry, "pratipadika_entry", None)
        pratipadika = getattr(pratipadika_entry, "pratipadika", None)
        if getattr(pratipadika, "is_avyaya", False):
            return True
        # अव्ययकृत्: a कृदन्त formed with क्त्वा, ल्यप् or तुमुन् is
        # indeclinable (क्त्वातोसुन्कसुनः १.१.४० and कृन्मेजन्तः १.१.३९), so
        # it has no liṅga to agree in -- वारयित्वा is a gerund, not a
        # masculine nominative, however the Kosha's Subanta wrapper presents
        # it. The krt suffix is read from vidyut's own Krdanta entry.
        krt = getattr(pratipadika_entry, "krt", None)
        if krt is not None and _strip_it_markers(str(krt)) in AVYAYA_KRT:
            return True
    return False


@dataclass
class SyntaxIssue:
    token_index: int
    token_text: str
    issue_type: str        # "karaka_error" | "agreement_error" | "upapada_error"
    title: str
    description: str
    suggested_text: Optional[str] = None
    rule_sutra: Optional[str] = None
    # Mirrors TokenResult.severity. A syntax finding is only a confirmed
    # defect when the morphology it rests on is unambiguous; where the
    # analysis itself offers several readings, the finding is offered for
    # human judgement instead of asserted.
    severity: str = "error"


@dataclass
class SamasaAnalysis:
    compound_text: str
    compound_type: str
    vigraha_vakya: str
    components: list[str]


# Coordinating particles. च and वा are postpositive in Sanskrit -- "A B च"
# and "A च B च" both mean "A and B" -- so a coordinator may follow the
# conjuncts rather than stand between them, and both shapes must be matched.
COORDINATING_PARTICLES = frozenset({"ca", "vA", "aTavA", "kiYca"})

# Cases that cannot themselves mark a kāraka role, so a nominal in one of
# them cannot be an adjunct competing with the verb's governed argument.
# शेषे षष्ठी (२.३.५०) defines षष्ठी as exactly the relation left over once
# every kāraka is assigned -- which is what makes a genitive in an argument
# slot a confirmable error, where an instrumental or locative would just be
# some other kāraka.
NON_KARAKA_VIBHAKTIS = frozenset({Vibhakti.Sasthi})

# Knowledge base of transitive verbs and their required cases
TRANSITIVE_DHATU_MAP: dict[str, str] = {
    "rakz": "रक्ष् (to protect)",
    "paW": "पठ् (to read)",
    "gam": "गम् (to go)",
    "KAd": "खाद् (to eat)",
    "liK": "लिख् (to write)",
    "pA": "पा (to drink)",
    "dfS": "दृश् / पश्य् (to see)",
    "tyaj": "त्यज् (to abandon)",
    "sev": "सेव् (to serve)",
    "kf": "कृ (to do)",
    "nI": "नी (to lead)",
    "Dfv": "धृ (to hold)",
    "han": "हन् (to slay)",
    "smar": "स्मृ (to remember)",
}

# Verbs requiring Caturthī (Sampradāna)
CATURTHI_DHATU_MAP: dict[str, tuple[str, str]] = {
    "ruc": ("रुच्यर्थानां प्रीयमाणः (१.४.३२)", "धातु 'रुच्' (रोचते) requires चतुर्थी (Recipient / प्रीयमाण)"),
    "dA": ("कर्मणा यमभिप्रेति स सम्प्रदानम् (१.४.३२)", "धातु 'दा / यच्छ्' (ददाति / यच्छति) requires चतुर्थी (सम्प्रदान)"),
    "yacC": ("कर्मणा यमभिप्रेति स सम्प्रदानम् (१.४.३२)", "धातु 'यच्छ्' requires चतुर्थी (सम्प्रदान)"),
    "kruD": ("क्रुधद्रुहेर्ष्यासूयार्थानां यं प्रति कोपः (१.४.३७)", "धातु 'क्रुध्' (क्रुध्यति) requires चतुर्थी"),
    "kup": ("क्रुधद्रुहेर्ष्यासूयार्थानां यं प्रति कोपः (१.४.३७)", "धातु 'कुप्' (कुप्यति) requires चतुर्थी"),
    "Irzy": ("क्रुधद्रुहेर्ष्यासूयार्थानां यं प्रति कोपः (१.४.३७)", "धातु 'ईर्ष्य्' requires चतुर्थी"),
}

# Verbs whose complement is the instrument of the action (karaṇa), not the
# object. क्रीड् means sport: the ball is what one plays with, so it stands
# in तृतीया (कर्तृकरणयोस्तृतीया २.३.१८). A lone ablative is not that करण.
TRTIYA_DHATU_MAP: dict[str, tuple[str, str]] = {
    "krIq": (
        "कर्तृकरणयोस्तृतीया (२.३.१८)",
        "धातु 'क्रीड्' (क्रीडति) takes the thing played with in तृतीया (करण).",
    ),
}

# Verbs requiring Pañcamī (Apādāna)
PANCHAMI_DHATU_MAP: dict[str, tuple[str, str]] = {
    "BI": ("भीत्रार्थानां भयहेतुः (१.४.२५)", "धातु 'भी' (बिभेति) requires पञ्चमी (भयहेतु)"),
    "trA": ("भीत्रार्थानां भयहेतुः (१.४.२५)", "धातु 'त्रा' (त्रायते) requires पञ्चमी"),
    "pramad": ("जुगुप्साविरामप्रमादार्थानामुपसंख्यानम् (१.४.२४)", "धातु 'प्रमद्' (प्रमाद्यति) requires पञ्चमी"),
}

# Upapadas requiring specific vibhaktis
UPAPADA_VIBHAKTI_MAP: dict[str, tuple[str, str, str]] = {
    "namaH": ("Caturthi", "नमःस्वस्तिस्वाहास्वधालंवषड्योगाच्च (२.३.२८)", "'नमः' requires चतुर्थी विभक्ति"),
    "namas": ("Caturthi", "नमःस्वस्तिस्वाहास्वधालंवषड्योगाच्च (२.३.२८)", "'नमः' requires चतुर्थी विभक्ति"),
    "svasti": ("Caturthi", "नमःस्वस्तिस्वाहास्वधालंवषड्योगाच्च (२.३.२८)", "'स्वस्ति' requires चतुर्थी विभक्ति"),
    "saha": ("Trtiya", "सहयुक्तेऽप्रधाने (२.३.१९)", "'सह' requires तृतीया विभक्ति"),
    "sAkam": ("Trtiya", "सहयुक्तेऽप्रधाने (२.३.१९)", "'साकम्' requires तृतीया विभक्ति"),
    "sArDam": ("Trtiya", "सहयुक्तेऽप्रधाने (२.३.१९)", "'सार्धम्' requires तृतीया विभक्ति"),
    "vinA": ("Dvitiya_Trtiya_Panchami", "पृथग्विनानानाभिस्तृतीयाऽन्यतरस्याम् (२.३.३२)", "'विना' requires द्वितीया, तृतीया, or पञ्चमी"),
    "vina": ("Dvitiya_Trtiya_Panchami", "पृथग्विनानानाभिस्तृतीयाऽन्यतरस्याम् (२.३.३२)", "'विना' requires द्वितीया, तृतीया, or पञ्चमी"),
    "alam": ("Trtiya", "अलमिति प्रतिषेधार्थे तृतीया", "'अलम्' (निषेधार्थे) requires तृतीया विभक्ति"),
    "bahiH": ("Panchami", "अपादाने पञ्चमी (२.३.२८)", "'बहिः' requires पञ्चमी विभक्ति"),
    "prati": ("Dvitiya", "लक्षणेत्थम्भूताख्यानभागवीप्सासु प्रतिपर्यनवः (१.४.९०)", "'प्रति' (towards) requires द्वितीया विभक्ति"),
}

# First- and second-person pronouns, by person and number, then case. A pronoun
# is outside the noun lexicon, so a case it governs (सह takes तृतीया: त्वया सह,
# not त्वं सह) is checked against this closed paradigm instead.
PRONOUN_PARADIGM: dict[tuple[str, str], dict[str, list[str]]] = {
    ("Uttama", "Eka"): {"Prathama": ["aham"], "Dvitiya": ["mAm", "mA"], "Trtiya": ["mayA"],
                        "Caturthi": ["mahyam", "me"], "Panchami": ["mat"],
                        "Sasthi": ["mama", "me"], "Saptami": ["mayi"]},
    ("Uttama", "Dvi"): {"Prathama": ["AvAm"], "Dvitiya": ["AvAm", "nO"], "Trtiya": ["AvAByAm"],
                        "Caturthi": ["AvAByAm", "nO"], "Panchami": ["AvAByAm"],
                        "Sasthi": ["AvayoH", "nO"], "Saptami": ["AvayoH"]},
    ("Uttama", "Bahu"): {"Prathama": ["vayam"], "Dvitiya": ["asmAn", "naH"], "Trtiya": ["asmABiH"],
                         "Caturthi": ["asmaByam", "naH"], "Panchami": ["asmat"],
                         "Sasthi": ["asmAkam", "naH"], "Saptami": ["asmAsu"]},
    ("Madhyama", "Eka"): {"Prathama": ["tvam"], "Dvitiya": ["tvAm", "tvA"], "Trtiya": ["tvayA"],
                          "Caturthi": ["tuByam", "te"], "Panchami": ["tvat"],
                          "Sasthi": ["tava", "te"], "Saptami": ["tvayi"]},
    ("Madhyama", "Dvi"): {"Prathama": ["yuvAm"], "Dvitiya": ["yuvAm", "vAm"], "Trtiya": ["yuvAByAm"],
                          "Caturthi": ["yuvAByAm", "vAm"], "Panchami": ["yuvAByAm"],
                          "Sasthi": ["yuvayoH", "vAm"], "Saptami": ["yuvayoH"]},
    ("Madhyama", "Bahu"): {"Prathama": ["yUyam"], "Dvitiya": ["yuzmAn", "vaH"], "Trtiya": ["yuzmABiH"],
                           "Caturthi": ["yuzmaByam", "vaH"], "Panchami": ["yuzmat"],
                           "Sasthi": ["yuzmAkam", "vaH"], "Saptami": ["yuzmAsu"]},
}
_PRONOUN_FORM_CASES: dict[str, tuple[tuple[str, str], set[str]]] = {}
for _pn, _cases in PRONOUN_PARADIGM.items():
    for _case, _forms in _cases.items():
        for _form in _forms:
            _PRONOUN_FORM_CASES.setdefault(_form, (_pn, set()))[1].add(_case)

# Pronoun person-number registry
PRONOUN_MAP: dict[str, tuple[str, str]] = {
    # 1st Person (अस्मद्)
    "aham": ("Uttama", "Eka"),
    "AvAm": ("Uttama", "Dvi"),
    "vayam": ("Uttama", "Bahu"),
    # 2nd Person (युष्मद्)
    "tvam": ("Madhyama", "Eka"),
    "yuvAm": ("Madhyama", "Dvi"),
    "yUyam": ("Madhyama", "Bahu"),
    # 3rd Person (तद्, एतद्, etc.)
    "saH": ("Prathama", "Eka"),
    "sas": ("Prathama", "Eka"),
    "sa": ("Prathama", "Eka"),
    "tO": ("Prathama", "Dvi"),
    "te": ("Prathama", "Bahu"),
    "sA": ("Prathama", "Eka"),
    "tAH": ("Prathama", "Bahu"),
    "tat": ("Prathama", "Eka"),
    "tAni": ("Prathama", "Bahu"),
    "ezaH": ("Prathama", "Eka"),
    "ezas": ("Prathama", "Eka"),
    "eza": ("Prathama", "Eka"),
    "ete": ("Prathama", "Bahu"),
    "etad": ("Prathama", "Eka"),
    "ezA": ("Prathama", "Eka"),
}

# तद्/एतद् pronoun liNga (gender) by surface form -- a closed paradigm, like
# PRONOUN_MAP above, used only to check pronoun-noun gender agreement.
PRONOUN_GENDER_MAP: dict[str, str] = {
    "saH": "Pum", "sas": "Pum", "sa": "Pum",
    "sA": "Stri",
    "tat": "Napumsaka",
    "ezaH": "Pum", "ezas": "Pum", "eza": "Pum",
    "ezA": "Stri",
    "etad": "Napumsaka",
}

# Well-known Sanskrit compounds database
KNOWN_SAMASAS: dict[str, SamasaAnalysis] = {
    "rAjapuruzaH": SamasaAnalysis(
        compound_text="राजपुरुषः",
        compound_type="षष्ठी-तत्पुरुष-समासः (Sasthi-Tatpurusha)",
        vigraha_vakya="राज्ञः पुरुषः",
        components=["राजन्", "पुरुष"],
    ),
    "vidyAlayaH": SamasaAnalysis(
        compound_text="विद्यालयः",
        compound_type="षष्ठी-तत्पुरुष-समासः (Sasthi-Tatpurusha)",
        vigraha_vakya="विद्यायाः आलयः",
        components=["विद्या", "आलय"],
    ),
    "pItAmbaraH": SamasaAnalysis(
        compound_text="पीताम्बरः",
        compound_type="बहुव्रीहि-समासः (Bahuvrihi)",
        vigraha_vakya="पीतं अम्बरं यस्य सः (श्रीकृष्णः/विष्णुः)",
        components=["पीत", "अम्बर"],
    ),
    "mahApuruzaH": SamasaAnalysis(
        compound_text="महापुरुषः",
        compound_type="कर्मधारय-समासः (Karmadharaya)",
        vigraha_vakya="महान् चासौ पुरुषः",
        components=["महत्", "पुरुष"],
    ),
    "daSaraTaputraH": SamasaAnalysis(
        compound_text="दशरथपुत्रः",
        compound_type="षष्ठी-तत्पुरुष-समासः (Sasthi-Tatpurusha)",
        vigraha_vakya="दशरथस्य पुत्रः",
        components=["दशरथ", "पुत्र"],
    ),
    "satsaNgadIkzA": SamasaAnalysis(
        compound_text="सत्सङ्गदीक्षा",
        compound_type="षष्ठी-तत्पुरुष-समासः (Sasthi-Tatpurusha)",
        vigraha_vakya="सत्सङ्गस्य दीक्षा",
        components=["सत्सङ्ग", "दीक्षा"],
    ),
}


class KarakaSyntaxEngine:
    """Performs Kāraka dependency verification, Subject-Verb agreement, and Samāsa analysis."""

    def __init__(self, verb_grammar: Optional[VerbGrammar] = None):
        self._vyakarana = Vyakarana()
        self._verb_grammar = verb_grammar

    # -- structured-grammar helpers -----------------------------------------
    #
    # These replace string-matching on a stringified Kosha description and
    # ad hoc stem+suffix concatenation with the actual grammatical categories
    # vidyut attaches to a recognised word, and with genuine re-derivation via
    # vidyut.prakriya (Vyakarana.derive) for any case/number/root the analysis
    # needs to check -- so results are correct for every stem class (a-stem,
    # u-stem, r-stem, consonant stem, ...), not only the ones a suffix rule
    # happened to cover.

    @staticmethod
    def _rank_nominal_entries(entries: list) -> list:
        """Order a token's candidate nominal readings, most-likely first.

        A surface form can be genuinely ambiguous in the Kosha (e.g. रामः
        also matches a rare कृदन्त bahuvacana reading of the unrelated root
        रम्, alongside the ordinary proper-noun reading). vidyut does not
        rank these by frequency, so an ordinary/basic nominal stem is
        preferred over a secondary (कृदन्त-derived) formation whenever both
        are available for the same surface form.
        """
        def rank(e):
            kind = type(e.pratipadika_entry).__name__
            return 0 if kind.endswith("Basic") else 1
        return sorted(entries, key=rank)

    def _case_form(self, nominal_entries: list, vibhakti, vacana=None, surface_slp1: str = "") -> Optional[str]:
        """Derive a token's own praatipadika in a different vibhakti/vacana.

        Re-derives the requested subanta form via Vyakarana on the same
        pratipadika and linga vidyut already recognised for this token, so
        the result is correct for the word's actual declension class
        instead of a generic (and frequently wrong) stem+suffix guess.

        One कृदन्त reading can derive two strings. Alphabetical order then
        picked शिशकिषकम् ahead of शिक्षकम्. A form that continues the printed
        stem wins.
        """
        if not nominal_entries:
            return None
        stem = surface_slp1[:-1] if surface_slp1 and surface_slp1[-1] in "HsmM" else surface_slp1
        fallback = None
        for entry in self._rank_nominal_entries(nominal_entries):
            try:
                args = entry.to_prakriya_args()
                sub = Pada.Subanta(
                    pratipadika=args.pratipadika,
                    linga=args.linga,
                    vibhakti=vibhakti,
                    vacana=vacana or args.vacana,
                )
                forms = {r.text for r in self._vyakarana.derive(sub)}
            except Exception:
                continue
            if not forms:
                continue
            if stem:
                hits = [form for form in forms if form.startswith(stem)]
                if hits:
                    return min(hits, key=len)
            if fallback is None:
                fallback = sorted(forms)[0]
        return fallback

    def _has_vibhakti(self, nominal_entries: list, vibhakti) -> bool:
        return any(e.vibhakti == vibhakti for e in nominal_entries)

    def _entry_vacana(self, nominal_entries: list) -> Optional[object]:
        """The vacana of a token's most-likely nominal reading (see _rank_nominal_entries)."""
        if not nominal_entries:
            return None
        return self._rank_nominal_entries(nominal_entries)[0].vacana

    def _prathama_lingas(self, tok) -> set:
        """The liNga(s) a token can carry when read as a Prathama-vibhakti
        nominal (subject/predicate-nominative position) -- from the तद्/एतद्
        pronoun paradigm, or from vidyut's own Subanta entries. Neuter nouns
        are not included via nominal_entries unless genuinely Prathama (their
        प्रथमा and द्वितीया happen to coincide, so this alone cannot
        distinguish subject from object; callers must only use this where
        no governing verb makes that distinction necessary)."""
        gender = _pronoun_lookup(PRONOUN_GENDER_MAP, tok.text_slp1)
        if gender is not None:
            return {gender}
        # A bare stem with no case ending at all (e.g. देव written plain,
        # about to combine with a following word into देवेन्द्रः) is not a
        # standalone Prathama nominal -- vidyut's Kosha can still surface a
        # Prathama-tagged homograph for the bare stem, but trusting it here
        # would call every unsandhied vowel-junction compound a gender clash.
        # H/m/M: masc./fem. visarga or neuter anusvara endings. A/I: feminine
        # A-stem and I-stem nominatives (बालिका, सुन्दरी, नदी, ...), which
        # never take a visarga at all, so their bare ending is already a
        # genuine case marker, not a stem fragment.  n: masculine शतृ
        # प्रथमा-एकवचन (पठन्, गच्छन्, …) -- the bare -n is the case marker.
        if not tok.text_slp1.endswith(("H", "m", "M", "A", "I", "n")):
            return set()
        prathama_entries = [e for e in tok.nominal_entries if e.vibhakti == Vibhakti.Prathama]
        if not prathama_entries:
            return set()
        # Every liNga available at the best rank, not just the first one
        # vidyut happened to return. Which of several equally-ranked Basic
        # homographs comes back first is an artefact of Kosha ordering, not
        # evidence: बाला carries five Basic Prathama readings, four Stri and
        # one Pum (an unrelated बाला stem), and reading only the first entry
        # made the correct पीताम्बरा बाला अस्ति look like a gender clash.
        #
        # The clash test is an intersection, so widening this set can only
        # ever suppress a finding, never manufacture one -- and a liNga the
        # analysis genuinely offers is a reading under which the two words do
        # agree, which is not a defect to report at any tier. Restricting to
        # one rank is what keeps this from collapsing: unioning across ranks
        # would drag in every कृदन्त-derived homograph and make almost any
        # liNga "possible" for almost any word, defeating the check.
        return {e.linga.name for e in self._top_rank_prathama(tok)}

    def _top_rank_prathama(self, tok) -> list:
        """A token's best-ranked Prathama Subanta readings -- ordinary/Basic
        preferred over the rarer कृदन्त-derived formations, the same
        precedence `_rank_nominal_entries` applies. Returned as a list rather
        than one entry, so callers can ask both what the liNga is and whether
        it is settled."""
        prathama = [e for e in getattr(tok, "nominal_entries", [])
                    if e.vibhakti == Vibhakti.Prathama]
        if not prathama:
            return []
        ranked = self._rank_nominal_entries(prathama)
        best_is_basic = type(ranked[0].pratipadika_entry).__name__.endswith("Basic")
        return [e for e in prathama
                if type(e.pratipadika_entry).__name__.endswith("Basic") == best_is_basic]

    def _later_agreeing_subject(self, tokens, verb_idx: int, verb_forms: list, verb_indices: list) -> bool:
        """True if a word after the verb, in the same clause, can be its कर्ता.

        A pure negative test ("is there a reading under which the verb agrees?"),
        so any Basic प्रथमा reading counts, as in the liṅga intersection; कृदन्त
        homographs are left out, since nearly any word has one. A pronoun counts
        by its paradigm. The scan stops at the next verb or an इति.
        """
        wanted = {(vf.purusha, vf.vacana) for vf in verb_forms}
        for k in range(verb_idx + 1, len(tokens)):
            tok = tokens[k]
            if k in verb_indices or _starts_new_clause(tok):
                break
            if _is_avyaya_token(tok):
                continue
            pron = _pronoun_lookup(PRONOUN_MAP, tok.text_slp1)
            if pron is not None:
                if (getattr(Purusha, pron[0]), getattr(Vacana, pron[1])) in wanted:
                    return True
                continue
            for entry in tok.nominal_entries:
                if not type(entry.pratipadika_entry).__name__.endswith("Basic"):
                    continue
                if entry.vibhakti in (Vibhakti.Prathama, Vibhakti.Sambodhana) and \
                        (Purusha.Prathama, entry.vacana) in wanted:
                    return True
        return False

    def _prathama_ambiguity(self, tok) -> tuple[bool, bool]:
        """(linga_is_ambiguous, vacana_is_ambiguous) for a token's Prathama reading.

        Reported per grammatical category, because each check may only be
        blocked by ambiguity in the categories it actually relies on. Verb
        agreement turns on vacana alone, so बालकाः -- whose top-rank Prathama
        readings are split Pum/Stri but agree on Bahu -- is perfectly solid
        ground for a कर्तृ-क्रिया error and must stay at error tier. The liṅga
        check is blocked by exactly the ambiguity the verb check ignores.

        "Ambiguous" means the morphological analysis *itself* offers more than
        one answer at its own top rank: several liṅgas, or several vacanas,
        among the best-ranked (Basic-preferred, see `_rank_nominal_entries`)
        Prathama readings. Ranking matters here -- counting raw Kosha entries
        instead would call वृक्षः ambiguous (30 readings) and lose a genuine
        gold-set gender error, whereas at top rank वृक्षः is unambiguously
        Pum/Eka and या really is Pum-or-Stri.

        A liṅga clash read off an analysis that was not sure of the liṅga in
        the first place is not a confirmed defect, so callers demote it to
        review rather than dropping it.
        """
        top = self._top_rank_prathama(tok)
        if not top:
            return False, False
        return (len({e.linga.name for e in top}) > 1,
                len({e.vacana.name for e in top}) > 1)

    def _vacana_is_undetermined(self, tok) -> bool:
        """True if the analysis does not settle the token's number.

        Verb agreement turns on vacana alone, so what matters is not which
        case won but whether every reading agrees on the number. The -ए ending
        of an a-stem is Saptamī *singular* and Prathamā/Dvitīyā *dual* at once,
        so स्थिते, युद्धे, निरोधे and सर्वात्मके carry both Eka and Dvi
        readings and cannot support a confirmed number mismatch -- these were
        locatives being read as nominative duals. The Prathamā/Dvitīyā
        syncretism that बालकाः and बालकौ show is harmless by the same measure:
        both readings give the same vacana, so the number is settled and the
        कर्तृ-क्रिया error stands.
        """
        entries = list(getattr(tok, "nominal_entries", []))
        if not entries:
            return False
        # A dropped visarga changes the number, not just the spelling. This
        # corpus (and Sanskrit print generally) writes -ā for -āḥ, so नरा
        # stands for नराः and प्रतिलोमा for प्रतिलोमाः: the Kosha reads the
        # bare form as Prathamā *singular* feminine while the sentence means
        # plural. The engine already treats visarga as a padānta variant when
        # *recognising* a word (PADANTA_FINAL_VARIANTS); the same variation
        # has to count when judging number, or the singular reading is taken
        # as settled and the verb reported as wrongly plural.
        restored = getattr(tok, "_visarga_restored_entries", None)
        if restored is None:
            restored = self._visarga_restored_entries(tok)
        entries += restored
        ranked = self._rank_nominal_entries(entries)
        best_is_basic = type(ranked[0].pratipadika_entry).__name__.endswith("Basic")
        top = [e for e in entries
               if type(e.pratipadika_entry).__name__.endswith("Basic") == best_is_basic]
        # A vocative singular (बालिके = "O girl") does not make a dual's number
        # doubtful: nobody addresses someone and then speaks of them in the
        # third person. A locative singular (ग्रामे) still does.
        return len({e.vacana.name for e in top
                    if not (e.vibhakti == Vibhakti.Sambodhana and e.vacana == Vacana.Eka)}) > 1

    def _visarga_restored_entries(self, tok) -> list:
        """Readings the token would have if a dropped visarga were restored.

        Only for a token written with a bare final long -ā, which is where the
        -āḥ / -ā ambiguity actually arises; a lookup helper is supplied by the
        engine so this stays a Kosha question, not a string one.
        """
        lookup = getattr(tok, "kosha_lookup", None)
        if lookup is None or not tok.text_slp1.endswith("A"):
            return []
        return [e for e in lookup(tok.text_slp1 + "H")
                if type(e).__name__.endswith("Subanta")]

    def _has_coordinated_subject(self, tokens, verb_idx: int) -> bool:
        """True if the words before this verb look like a coordinated (द्वन्द्व)
        subject, whose number is the *combined* count of its conjuncts.

        Two singular subjects joined by च act as a dual: तस्य पुत्रः कन्या च
        वर्तेते is correct Sanskrit, and the singular वर्तते that a
        conjunct-by-conjunct reading demands would corrupt it. The
        subject-verb check reads one nominal's vacana and cannot see that it
        is one of several, so it is suppressed here rather than allowed to
        assert.

        This is a purely local pattern -- is there a coordinating particle
        among the nominals preceding this verb -- not a structural judgement
        about which nominal binds to what. It deliberately requires *two or
        more* prathamā-capable nominals as well as the particle, so an
        unrelated च elsewhere in a single-subject sentence does not silence a
        genuine agreement error.
        """
        nominals = 0
        coordinator = False
        for idx in range(verb_idx):
            tok = tokens[idx]
            if tok.text_slp1 in COORDINATING_PARTICLES:
                coordinator = True
                continue
            if _is_avyaya_token(tok):
                continue
            if _pronoun_lookup(PRONOUN_MAP, tok.text_slp1) is not None:
                continue
            if any(e.vibhakti == Vibhakti.Prathama for e in self._top_rank_entries(tok)):
                nominals += 1
        return coordinator and nominals >= 2

    def _top_rank_entries(self, tok) -> list:
        """A token's nominal readings at its own best rank (Basic-preferred).

        Lower-ranked कृदन्त homographs are noise for every question asked of
        them here, and vidyut does not order entries by frequency, so each
        check that inspects a token's grammar looks at this set rather than at
        every entry or at an arbitrary first one.
        """
        entries = getattr(tok, "nominal_entries", [])
        if not entries:
            return []
        ranked = self._rank_nominal_entries(entries)
        best_is_basic = type(ranked[0].pratipadika_entry).__name__.endswith("Basic")
        return [e for e in entries
                if type(e.pratipadika_entry).__name__.endswith("Basic") == best_is_basic]

    def _has_basic_prathama_reading(self, tok) -> bool:
        """True if the token has an independent nominal identity in प्रथमा.

        `Basic` is vidyut's own marker for a प्रातिपदिक listed in its own
        right, as against `Krdanta`, which is a participle *of a root* and so
        is not evidence of a separate nominal word at all. A genuine तिङन्त
        such as गच्छति or पठति has only Krdanta homographs (the शतृ forms of
        the very same धातु); a noun that merely happens to collide with some
        paradigm cell -- भरतः, रामः -- has Basic ones. That difference is the
        signal used to decide which of two competing readings is the verb.
        """
        return any(
            type(e.pratipadika_entry).__name__.endswith("Basic")
            and e.vibhakti == Vibhakti.Prathama
            for e in self._top_rank_entries(tok)
        )

    def _sole_argument_candidate(self, tokens, verb_idx: int, verb_indices: list):
        """The one nominal that can be this verb's governed argument, or None.

        Returns None -- asserting nothing -- unless the sentence is narrow
        enough for the answer to be certain without a dependency parse:

        * **one finite verb only.** With two verbs there are two clauses and
          nothing here can say which one a given nominal belongs to.
        * **every pre-verb word analysed.** An unrecognised token could itself
          be the argument, so its presence makes the field unknown.
        * **exactly one non-Prathamā nominal.** The Prathamā one is the कर्ता;
          if exactly one other nominal remains, it is the argument by
          elimination. With two or more, choosing between them is precisely
          the binding problem a parser is needed for, and guessing is how the
          old check produced its false positives.

        Cross-clause binding and multi-nominal disambiguation are out of scope
        for this phase by construction, not by omission.
        """
        if len(verb_indices) != 1:
            return None
        candidate = None
        for n_idx in range(verb_idx):
            tok = tokens[n_idx]
            if _is_avyaya_token(tok):
                continue
            if _pronoun_lookup(PRONOUN_MAP, tok.text_slp1) is not None:
                continue
            top = self._top_rank_entries(tok)
            if not top:
                return None
            vibhaktis = {e.vibhakti for e in top}
            if vibhaktis <= {Vibhakti.Prathama, Vibhakti.Sambodhana}:
                continue          # the subject / a vocative
            if candidate is not None:
                return None       # more than one candidate: needs a parser
            candidate = (n_idx, tok, vibhaktis)
        return candidate

    def _prathama_is_also_dvitiya(self, tok) -> bool:
        """True if a best-ranked Prathama reading is spelled identically in
        Dvitiya for the same prAtipadika, liNga and vacana -- genuine
        nominative/accusative syncretism (every dual in -au, every neuter
        in -am), not an unrelated homograph under some other stem."""
        def key(e):
            return (getattr(e.pratipadika_entry, "lemma", None), e.linga, e.vacana)
        top = {key(e) for e in self._top_rank_prathama(tok)}
        return any(e.vibhakti == Vibhakti.Dvitiya and key(e) in top
                   for e in getattr(tok, "nominal_entries", []))

    def _prathama_vacana(self, tok):
        """The vacana of a token's best-ranked *Prathama* reading, or None."""
        prathama = [e for e in getattr(tok, "nominal_entries", [])
                    if e.vibhakti == Vibhakti.Prathama]
        if not prathama:
            return None
        return self._rank_nominal_entries(prathama)[0].vacana

    def _identify_dhatu_hint(self, verb_readings: list, hint_map: dict, fallback_slp1: str) -> Optional[str]:
        """Find which lexical dhatu-hint (a key of hint_map) names this verb's
        actual root, preferring the root vidyut's own derivation engine
        identified (verb_readings) over surface-string prefix matching, which
        breaks for any verb class with reduplication or guna/vrddhi changes
        (e.g. ददाति from दा does not start with 'dA')."""
        if self._verb_grammar and verb_readings:
            codes = {vf.dhatu_code for vf in verb_readings}
            for hint in hint_map:
                if any(self._verb_grammar.root_matches(code, hint) for code in codes):
                    return hint
        for hint in hint_map:
            if fallback_slp1.startswith(hint):
                return hint
        return None

    def _gender_faithful_entries(self, tok) -> list:
        """Subanta readings whose gender is one the stem itself lists.

        Kosha declines बालक in the neuter as well as the masculine, and the
        neuter प्रथमा is spelled बालकम् — the same as the masculine द्वितीया.
        The stem's own lingas are [Pum], so that neuter प्रथमा is not a
        reading of this word. कृदन्त homographs of other roots are not either.
        """
        out = []
        for entry in getattr(tok, "nominal_entries", []):
            stem = entry.pratipadika_entry
            if type(stem).__name__.endswith("Krdanta"):
                continue
            # The Kosha's own gender list is wrong for some everyday nouns
            # (पुस्तक is neuter, listed masculine); a curated table wins.
            lingas = getattr(stem, "lingas", None)
            fix = GENDER_FIX.get(getattr(stem, "lemma", None))
            # Only a single-gender entry is corrected. A stem the Kosha gives
            # two or three genders (गुरु: teacher, or heavy) is an adjective too.
            if fix and (not lingas or len(set(lingas)) < 2):
                lingas = fix
            if lingas and entry.linga not in set(lingas):
                continue
            out.append(entry)
        return out

    def _faithful_top(self, tok) -> list:
        entries = self._gender_faithful_entries(tok)
        if not entries:
            return []
        ranked = self._rank_nominal_entries(entries)
        best_is_basic = type(ranked[0].pratipadika_entry).__name__.endswith("Basic")
        return [e for e in entries
                if type(e.pratipadika_entry).__name__.endswith("Basic") == best_is_basic]

    def _governs_accusative(self, v_tok) -> bool:
        """True when this verb's karma is द्वितीया.

        The plain hint ``gam`` is not a substring of vidyut's औपदेशिक
        ``ga\\mx~`` (the anusvāra is written with a slash), so गच्छति would
        otherwise not count as गम्.
        """
        if self._identify_dhatu_hint(v_tok.verb_readings, TRANSITIVE_DHATU_MAP, v_tok.text_slp1):
            return True
        if not self._verb_grammar:
            return False
        for vf in v_tok.verb_readings:
            entry = self._verb_grammar._entries.get(vf.dhatu_code)
            if entry is None:
                continue
            raw = entry.dhatu.aupadeshika.replace("\\", "")
            if "gam" in raw:
                return True
        return False

    def _frame_forms(self, noun_class: str) -> dict[str, list[tuple[str, Vibhakti, Vacana]]]:
        """Surface form -> [(stem, vibhakti, vacana)] for every noun of a class.

        Derived once from the stems in NOUN_CLASSES, so a form is judged by what
        the word really is, not by how the Kosha happens to read it (ग्रामेण is
        read there as a participle of an unrelated stem).
        """
        cache = self.__dict__.setdefault("_frame_form_cache", {})
        if noun_class in cache:
            return cache[noun_class]
        forms: dict[str, list[tuple[str, Vibhakti, Vacana]]] = {}
        for stem, linga in NOUN_CLASSES[noun_class].items():
            for vibhakti in (Vibhakti.Prathama, Vibhakti.Dvitiya, Vibhakti.Trtiya,
                             Vibhakti.Caturthi, Vibhakti.Panchami, Vibhakti.Sasthi,
                             Vibhakti.Saptami, Vibhakti.Sambodhana):
                for vacana in (Vacana.Eka, Vacana.Dvi, Vacana.Bahu):
                    for text in decline(stem, linga, vibhakti, vacana):
                        forms.setdefault(text, []).append((stem, vibhakti, vacana))
        cache[noun_class] = forms
        return forms

    def _frame_verb_roots(self, v_tok) -> Optional[set[str]]:
        """Exact roots of a finite active verb, or None if it is not one.

        The root is matched exactly: याच् must not pass as या. A passive is a
        different frame (the agent is instrumental), so it takes no part.
        """
        if not self._verb_grammar or not v_tok.verb_readings:
            return None
        if any(vf.prayoga != Prayoga.Kartari for vf in v_tok.verb_readings):
            return None
        return {self._verb_grammar.clean_root(vf.aupadeshika) for vf in v_tok.verb_readings}

    def _frame_verb_info(self, v_tok) -> tuple[Optional[str], set]:
        """(voice, roots) of a finite verb, or (None, empty) if it is neither.

        Active verbs come from the verb grammar, passives from the lexicon's own
        tiṅanta entries. Mixed or unknown voice returns nothing, so no frame
        acts on a verb whose voice is in doubt.
        """
        roots = self._frame_verb_roots(v_tok)
        if roots:
            return "kartari", roots
        tins = self._tinanta_entries(v_tok)
        if tins and all(getattr(t, "prayoga", None) == Prayoga.Karmani for t in tins):
            names = {getattr(getattr(t, "dhatu_entry", None), "clean_text", None) for t in tins}
            names.discard(None)
            if names:
                return "karmani", names
        return None, set()

    def _has_absolutive(self, tokens) -> bool:
        """True if the sentence holds a gerund or infinitive (गत्वा, पठितुम्).

        Such a form is a second verb with arguments of its own, so विद्यालयं
        in विद्यालयं गत्वा पठति belongs to गत्वा, not to the finite verb.
        """
        for tok in tokens:
            for entry in getattr(tok, "nominal_entries", []):
                krt = getattr(getattr(entry, "pratipadika_entry", None), "krt", None)
                if krt is not None and _strip_it_markers(str(krt)) in AVYAYA_KRT:
                    return True
        return False

    def _frame_issues(self, tokens, verb_indices) -> list:
        """Case errors that need to know what kind of word a noun is.

        See app/semantic_frames.py. Each frame names a verb, a class of noun and
        the cases that class cannot take beside that verb. One error is raised
        only when all of these hold:

        * the sentence has one finite verb, and it is the frame's verb;
        * exactly one noun of the class is in a wrong case, and *every*
          possible reading of it is wrong (विद्यालये is also a neuter dual
          accusative, so it is never flagged);
        * no other word could itself be the governed argument. Anything that
          is not plainly a subject, an indeclinable, a pronoun, a partner noun
          of the frame, or in a case the frame tolerates, makes it silent:
          ग्रामं विद्यालयेन गच्छति has a destination already, so the
          instrumental may be a genuine "via".
        """
        # A noun that is spelled like a verb form (माता, रामः) is not the verb:
        # only a word with no noun reading counts, and there must be exactly one.
        real_verbs = [i for i in verb_indices if not self._faithful_top(tokens[i])]
        if len(real_verbs) != 1 or self._has_absolutive(tokens):
            return []
        v_idx = real_verbs[0]
        v_tok = tokens[v_idx]
        voice, roots = self._frame_verb_info(v_tok)
        lemma = v_tok.lemma or ""
        if not roots and lemma not in PREFIXED_FRAME_LEMMAS:
            return []

        found_issues: list = []
        for frame in FRAMES:
            if lemma in frame.lemmas:
                pass
            elif not roots or voice != frame.voice or not roots <= frame.roots:
                continue
            issue = self._apply_frame(frame, tokens, v_idx, v_tok)
            if issue is not None:
                found_issues.append(issue)
        return found_issues

    @staticmethod
    def _frame_key(slp1: str) -> str:
        """Printed final anusvāra (शिष्यं) is the final म् the class derives (शिष्यम्)."""
        return slp1[:-1] + "m" if slp1.endswith("M") else slp1

    def _apply_frame(self, frame, tokens, v_idx: int, v_tok):
        forms = self._frame_forms(frame.noun_class)
        wrong = {getattr(Vibhakti, name) for name in frame.wrong}
        allowed_extra = {getattr(Vibhakti, name) for name in frame.extra_ok}

        # The noun in a wrong case. Its readings come from the class's own
        # derivation; failing that, from the Kosha when the engine knows its stem.
        targets = []
        review_only = False
        class_stems = set(NOUN_CLASSES[frame.noun_class])
        for i, tok in enumerate(tokens):
            if i == v_idx:
                continue
            readings = forms.get(self._frame_key(tok.text_slp1))
            if readings:
                # Vidyut derives some stems oddly from the bare stem (गीता comes
                # back as a तृतीया only). Every reading the word's own lexicon
                # entry gives must also be a derived one, or the derivation is
                # not to be trusted and nothing is said.
                kosha = {e.vibhakti for e in self._faithful_top(tok)} - {Vibhakti.Sambodhana}
                if kosha and not kosha <= {vib for _, vib, _ in readings}:
                    continue
                bad = [r for r in readings if r[1] in wrong]
                rest = [r for r in readings if r[1] not in wrong]
                # पुस्तके is the locative, but also the neuter dual accusative
                # ("two books"), which is right. When the only other readings
                # are such duals and the fix is द्वितीया, it is offered for
                # review, not asserted.
                dual_only = bool(rest) and frame.fix == "Dvitiya" and all(
                    vib in (Vibhakti.Prathama, Vibhakti.Dvitiya, Vibhakti.Sambodhana)
                    and vac == Vacana.Dvi
                    for _, vib, vac in rest
                )
                if bad and (not rest or dual_only):
                    stem_, vac_ = bad[0][0], bad[0][2]
                    targets.append((i, stem_, vac_, bool(rest)))
                continue
            # A word the Kosha accepts but the class does not derive (गुरुणः):
            # trust the Kosha only when the stem is a class stem and every
            # gender-faithful reading is wrong.
            stem = transliterate(tok.lemma or "", Scheme.Devanagari, Scheme.Slp1)
            top = self._faithful_top(tok)
            if stem in class_stems and top and {e.vibhakti for e in top} <= wrong:
                targets.append((i, stem, self._rank_nominal_entries(top)[0].vacana, False))
        if len(targets) != 1:
            return None
        n_idx, stem, vacana, review_only = targets[0]
        n_tok = tokens[n_idx]

        partner_forms = self._frame_forms(frame.partner_class) if frame.partner_class else {}
        if frame.partner_class and not any(
            self._frame_key(tokens[i].text_slp1) in partner_forms
            for i in range(len(tokens)) if i not in (v_idx, n_idx)
        ):
            return None

        for i, tok in enumerate(tokens):
            if i in (v_idx, n_idx) or _is_avyaya_token(tok):
                continue
            if _pronoun_lookup(PRONOUN_MAP, tok.text_slp1) is not None:
                continue
            if frame.partner_class and self._frame_key(tok.text_slp1) in partner_forms:
                continue
            here = {e.vibhakti for e in self._faithful_top(tok)}
            subject_like = Vibhakti.Prathama in here or (bool(here) and here <= {Vibhakti.Sambodhana})
            if subject_like and not here & {Vibhakti.Dvitiya, Vibhakti.Caturthi}:
                continue
            if here and here <= allowed_extra:
                continue
            return None

        linga = NOUN_CLASSES[frame.noun_class][stem]
        fixed = decline(stem, linga, getattr(Vibhakti, frame.fix), vacana)
        if not fixed:
            return None
        # Several strings can come back; the one that continues the printed
        # word is the right one (प्रजायै, not प्रजै).
        surface = n_tok.text_slp1
        def shared(form: str) -> int:
            n = 0
            for a, b in zip(form, surface):
                if a != b:
                    break
                n += 1
            return n
        best = sorted(fixed, key=lambda f: (-shared(f), len(f), f))[0]
        # Vidyut derives some stems oddly from the bare stem (प्रजा -> प्रजै).
        # The lexicon entry for this very word gives the engine's usual answer;
        # whichever of the two continues the printed word further wins, and a
        # tie keeps the derived form.
        same_stem = [e for e in n_tok.nominal_entries
                     if getattr(e.pratipadika_entry, "lemma", None) == stem]
        from_entry = self._case_form(
            same_stem, getattr(Vibhakti, frame.fix), vacana, surface_slp1=surface) if same_stem else None
        if from_entry and shared(from_entry) > shared(best):
            best = from_entry
        suggested = transliterate(best, Scheme.Slp1, Scheme.Devanagari)
        if suggested.endswith("म्"):
            suggested = suggested[:-2] + "ं"

        found = "/".join(sorted(
            {vib.name for _, vib, _ in forms.get(self._frame_key(n_tok.text_slp1), [])
             if vib in wrong}
            or {e.vibhakti.name for e in self._faithful_top(n_tok)}
        ))
        description = frame.desc.format(
            verb=v_tok.text_deva, noun=n_tok.text_deva, found=found, fix=frame.fix)
        if review_only:
            description += (
                f" '{n_tok.text_deva}' can also be read as a dual object (two of them), "
                f"which would be correct, so this is offered for review. If one is meant, "
                f"write '{suggested}'."
            )
        return SyntaxIssue(
            token_index=n_idx,
            token_text=n_tok.text_deva,
            issue_type="karaka_error",
            title=frame.title,
            description=description,
            suggested_text=suggested,
            rule_sutra=frame.sutra,
            severity="review" if review_only else "error",
        )

    # ------------------------------------------------------------------
    # Agreement of an adjective or demonstrative with its noun
    # ------------------------------------------------------------------

    def _modifier_forms(self) -> dict[str, list[tuple[str, str, Linga, Vibhakti, Vacana]]]:
        """Surface form -> [(kind, lemma, linga, vibhakti, vacana)] for every modifier.

        kind is "adj" or one of the demonstrative families. Built once. An
        adjective enters only if vidyut derives its three singular nominatives
        exactly as semantic_frames writes them, so a bad entry excludes itself.
        """
        cache = self.__dict__.get("_modifier_form_cache")
        if cache is not None:
            return cache
        forms: dict[str, list[tuple[str, str, Linga, Vibhakti, Vacana]]] = {}
        cases = (Vibhakti.Prathama, Vibhakti.Dvitiya, Vibhakti.Trtiya, Vibhakti.Caturthi,
                 Vibhakti.Panchami, Vibhakti.Sasthi, Vibhakti.Saptami)
        numbers = (Vacana.Eka, Vacana.Dvi, Vacana.Bahu)

        def deva(text: str) -> str:
            return transliterate(text, Scheme.Devanagari, Scheme.Slp1)

        def add(surface: str, kind: str, lemma: str, linga, vibhakti, vacana) -> None:
            entry = (kind, lemma, linga, vibhakti, vacana)
            bucket = forms.setdefault(surface, [])
            if entry not in bucket:
                bucket.append(entry)

        for stem_d, fems_d, m_d, f_d, n_d in _ADJ_ROWS:
            stem = deva(stem_d)
            fems = [deva(x) for x in fems_d]
            if not (
                deva(m_d) in decline(stem, Linga.Pum, Vibhakti.Prathama, Vacana.Eka)
                and deva(n_d) in decline(stem, Linga.Napumsaka, Vibhakti.Prathama, Vacana.Eka)
                and any(deva(f_d) in decline(f, Linga.Stri, Vibhakti.Prathama, Vacana.Eka)
                        for f in fems + [stem])
            ):
                continue
            for vib in cases:
                for vac in numbers:
                    for linga in (Linga.Pum, Linga.Napumsaka):
                        for text in decline(stem, linga, vib, vac):
                            add(text, "adj", stem, linga, vib, vac)
                    for f in fems + [stem]:
                        for text in decline(f, Linga.Stri, vib, vac):
                            add(text, "adj", stem, Linga.Stri, vib, vac)

        names = {"Pum": Linga.Pum, "Stri": Linga.Stri, "Napumsaka": Linga.Napumsaka}
        for table, bases in ((MATUP_ENDINGS, MATUP_ADJECTIVES), (MAHAT_ENDINGS, ("mah",))):
            for base in bases:
                for (linga_n, vib_n, vac_n), ending in table.items():
                    add(base + ending, "adj", base + "at", names[linga_n],
                        getattr(Vibhakti, vib_n), getattr(Vacana, vac_n))

        for family, cells in DEMONSTRATIVE_PRATHAMA.items():
            for (linga_n, vac_n), text in cells.items():
                add(text, family, family, names[linga_n], Vibhakti.Prathama, getattr(Vacana, vac_n))

        self._modifier_form_cache = forms
        return forms

    def _modifier_suggestion(self, kind: str, lemma: str, linga, vibhakti, vacana) -> Optional[str]:
        """The modifier's form in the noun's gender, number and case, or None."""
        if kind != "adj":
            cell = DEMONSTRATIVE_PRATHAMA[kind].get((linga.name, vacana.name))
            return cell if vibhakti == Vibhakti.Prathama else None
        # Words written out: -मत्, -वत्, महत्.
        for table, bases in ((MATUP_ENDINGS, MATUP_ADJECTIVES), (MAHAT_ENDINGS, ("mah",))):
            for base in bases:
                if lemma == base + "at":
                    ending = table.get((linga.name, vibhakti.name, vacana.name))
                    return base + ending if ending else None
        row = next((r for r in _ADJ_ROWS
                    if transliterate(r[0], Scheme.Devanagari, Scheme.Slp1) == lemma), None)
        if row is None:
            return None
        candidates = ([transliterate(x, Scheme.Devanagari, Scheme.Slp1) for x in row[1]] + [lemma]
                      if linga == Linga.Stri else [lemma])
        for stem in candidates:
            out = sorted(decline(stem, linga, vibhakti, vacana))
            if out:
                return out[0]
        return None

    def _noun_readings(self, tok) -> set:
        """(linga, vibhakti, vacana) of the word read as an ordinary noun, or empty.

        Only plain noun stems count, and only in a gender the stem really has:
        a participle or a gender the lexicon invents is not evidence.
        """
        out = set()
        for entry in self._gender_faithful_entries(tok):
            if type(entry.pratipadika_entry).__name__.endswith("Krdanta"):
                continue
            # The vocative is spelled like the nominative, and the lexicon
            # sometimes gives only the vocative reading of a word.
            vibhakti = Vibhakti.Prathama if entry.vibhakti == Vibhakti.Sambodhana else entry.vibhakti
            out.add((entry.linga, vibhakti, entry.vacana))
        return out

    def _modifier_agreement_issues(self, tokens, verb_indices) -> list:
        """An adjective or demonstrative that does not agree with the noun it stands by.

        सुन्दरः बालिका, सः बालिका, सुन्दरं बालकः: a modifier and its noun share
        gender, number and case. Two safeguards keep this from firing on free
        word order:

        * only words in the *same case* are compared. वीरः रामं पश्यति is fine:
          वीरः is a subject, रामं an object, and they are not one phrase;
        * a neuter noun whose नominative is spelled like its accusative
          (फलम्) is not held against a masculine pronoun: सः फलम् खादति is
          correct, the pronoun being the subject.
        """
        forms = self._modifier_forms()
        issues: list = []
        n = len(tokens)
        # The copula (अस्ति, सन्ति, भवति) is a verb whatever bogus noun reading the
        # lexicon also gives it; any other word spelled like a verb form but
        # also a noun (फलानि, माता) is not the verb.
        copula_idx = set()
        for vi in verb_indices:
            readings = tokens[vi].verb_readings
            if readings and self._verb_grammar and {
                self._verb_grammar.clean_root(vf.aupadeshika) for vf in readings
            } & {"as", "BU"}:
                copula_idx.add(vi)
        verb_indices = [i for i in verb_indices if i in copula_idx or not self._faithful_top(tokens[i])]
        verbs = set(verb_indices)

        def modifier_of(tok):
            return forms.get(self._frame_key(tok.text_slp1))

        # A list ("A, B, C च") is a run of separate items, not one phrase.
        if any(t.text_slp1 in COORDINATING_PARTICLES for t in tokens):
            return []

        def is_verbish(tok) -> bool:
            # A tense form with no plain-noun reading (पश्यन्ति). A noun that
            # merely shares its spelling with a verb root (फलम्) is a noun.
            return (bool(tok.verb_readings) or bool(self._tinanta_entries(tok))) and not self._faithful_top(tok)

        for i, tok in enumerate(tokens):
            mod = modifier_of(tok)
            if not mod or i in verbs and tok.verb_readings and not self._faithful_top(tok):
                continue
            if _starts_new_clause(tok):
                continue

            # The noun it stands by: the next word that is not itself a modifier.
            j = i + 1
            while j < n and modifier_of(tokens[j]) and j not in verbs:
                j += 1
            attributive = (
                j < n and j not in verbs and not _is_avyaya_token(tokens[j])
                and not is_verbish(tokens[j])
            )
            target = None
            if attributive:
                target = j
            elif j in copula_idx or j >= n:
                # Predicate adjective: बालिका सुन्दरी अस्ति. It agrees with the subject, which
                # is the nearest earlier word with a nominative reading.
                if j in copula_idx and any(m[0] == "adj" for m in mod):
                    for k in range(i - 1, -1, -1):
                        if k in verbs or modifier_of(tokens[k]) or _is_avyaya_token(tokens[k]):
                            continue
                        if any(r[1] == Vibhakti.Prathama for r in self._noun_readings(tokens[k])):
                            target = k
                            break
            if target is None or _starts_new_clause(tokens[target]):
                continue
            noun = tokens[target]
            if _pronoun_lookup(PRONOUN_MAP, noun.text_slp1) is not None:
                continue
            noun_reads = self._noun_readings(noun)
            if not noun_reads:
                continue

            mod_reads = {(m[2], m[3], m[4]) for m in mod}
            mod_cases = {r[1] for r in mod_reads}
            shared_cases = mod_cases & {r[1] for r in noun_reads}
            if not shared_cases:
                continue          # a different role: not one phrase
            # A modifier with a reading in some case the noun cannot have may
            # belong to another phrase (an adverbial सुन्दरं, a locative प्रिये).
            if not mod_cases <= {r[1] for r in noun_reads}:
                continue
            if mod_reads & noun_reads:
                continue          # they agree in some reading
            # It may instead end the phrase before it: तीक्ष्णानि after
            # गन्धद्रव्याणि, with the next phrase beginning right after.
            if target == j and i > 0:
                before = tokens[i - 1]
                if not modifier_of(before) and not _is_avyaya_token(before):
                    if {(r[0], r[1], r[2]) for r in self._noun_readings(before)} & mod_reads:
                        continue
            kinds = {m[0] for m in mod}

            # The neuter whose nominative equals its accusative (फलम्, पुष्पं):
            # after a demonstrative it is the object, so say nothing; after an
            # adjective it still cannot be spoken of unless a subject stands
            # elsewhere or the verb is a copula.
            noun_cases = {r[1] for r in noun_reads}
            ambiguous_neuter = (
                Vibhakti.Prathama in noun_cases and Vibhakti.Dvitiya in noun_cases
                and all(r[0] == Linga.Napumsaka for r in noun_reads if r[1] in (Vibhakti.Prathama, Vibhakti.Dvitiya))
            )
            if ambiguous_neuter and shared_cases <= {Vibhakti.Prathama}:
                if kinds != {"adj"}:
                    continue
                other_subject = any(
                    k not in (i, target) and k not in verbs and not modifier_of(tokens[k])
                    and not _is_avyaya_token(tokens[k])
                    and any(r[1] == Vibhakti.Prathama for r in self._noun_readings(tokens[k]))
                    for k in range(n)
                )
                if not (other_subject or (set(verb_indices) & copula_idx)):
                    continue

            # Correct the modifier into the noun's gender, number and case.
            want = sorted(
                (r for r in noun_reads if r[1] in shared_cases),
                key=lambda r: (r[1] != Vibhakti.Prathama, r[0].name, r[2].name),
            )
            suggestion = None
            kind, lemma = mod[0][0], mod[0][1]
            for linga, vib, vac in want:
                suggestion = self._modifier_suggestion(kind, lemma, linga, vib, vac)
                if suggestion:
                    break
            if not suggestion:
                continue
            shown = transliterate(suggestion, Scheme.Slp1, Scheme.Devanagari)
            if shown.endswith("म्"):
                shown = shown[:-2] + "ं"
            if shown == tok.text_deva:
                continue
            mod_g = "/".join(sorted({r[0].name for r in mod_reads}))
            noun_g = "/".join(sorted({r[0].name for r in noun_reads if r[1] in shared_cases}))
            issues.append(SyntaxIssue(
                token_index=i,
                token_text=tok.text_deva,
                issue_type="agreement_error",
                title="Modifier Agreement Error (विशेषण-विशेष्य-अन्वय-दोषः)",
                description=(
                    f"'{tok.text_deva}' ({mod_g}) must agree with '{noun.text_deva}' ({noun_g}) "
                    f"in liṅga, vacana and vibhakti."
                ),
                suggested_text=shown,
                rule_sutra="विशेषणं विशेष्येण बहुलम् (२.१.५७) / सरूपाणामेकशेष",
            ))
        return issues

    def _accusative_kartā(self, tokens, verb_indices) -> list:
        """A masculine or feminine accusative standing where the कर्ता should be.

        गच्छति is कर्तरि, so the agent is already expressed by the तिङ् and
        the agent noun takes प्रथमा (प्रतिपदिकार्थलिङ्गपरिमाणवचनमात्रे प्रथमा,
        २.३.४६). बालकम् विद्यालयं गच्छति has no such nominative: बालकम् can
        only be द्वितीया of masculine बालक, and विद्यालयं, beside the verb,
        is the कर्म. The repair is the प्रथमा of that same stem and number.

        A real nominative, a pronoun, a coordinator, a neuter -अम् (where
        प्रथमा and द्वितीया are the same word), or a lone object with the
        agent left unsaid (वनं गच्छति) is left alone.
        """
        if len(verb_indices) != 1:
            return []
        if any(t.text_slp1 in COORDINATING_PARTICLES for t in tokens):
            return []
        v_idx = verb_indices[0]
        v_tok = tokens[v_idx]
        kartari = [
            vf for vf in v_tok.verb_readings
            if vf.lakara == Lakara.Lat
            and vf.prayoga == Prayoga.Kartari
            and vf.purusha == Purusha.Prathama
        ]
        if not kartari:
            return []
        if not self._governs_accusative(v_tok):
            return []

        nominals = []
        for i in range(v_idx):
            tok = tokens[i]
            if _is_avyaya_token(tok):
                continue
            if _pronoun_lookup(PRONOUN_MAP, tok.text_slp1) is not None:
                return []
            top = self._faithful_top(tok)
            if not top:
                return []
            nominals.append((i, tok, top, {e.vibhakti for e in top}))

        if len(nominals) != 2:
            return []
        if any(Vibhakti.Prathama in vibs for *_, vibs in nominals):
            return []
        earlier_i, earlier, earlier_top, earlier_vibs = nominals[0]
        _later_i, _later, _later_top, later_vibs = nominals[1]
        if Vibhakti.Dvitiya not in later_vibs:
            return []
        if not (earlier_vibs <= {Vibhakti.Dvitiya}):
            return []

        suggested_slp1 = self._case_form(earlier_top, Vibhakti.Prathama, surface_slp1=earlier.text_slp1)
        if suggested_slp1 is None:
            return []
        suggested = transliterate(suggested_slp1, Scheme.Slp1, Scheme.Devanagari)
        if suggested == earlier.text_deva:
            return []
        return [
            SyntaxIssue(
                token_index=earlier_i,
                token_text=earlier.text_deva,
                issue_type="karaka_error",
                title="Subject Case Error (कर्ता-प्रथमा-दोषः)",
                description=(
                    f"'{v_tok.text_deva}' is कर्तरि, so its agent stands in प्रथमा. "
                    f"'{earlier.text_deva}' is द्वितीया, and "
                    f"'{nominals[1][1].text_deva}' is the कर्म."
                ),
                suggested_text=suggested,
                rule_sutra="प्रतिपदिकार्थलिङ्गपरिमाणवचनमात्रे प्रथमा (२.३.४६)",
            )
        ]

    def _nominative_object(self, tokens, verb_indices) -> list:
        """A प्रथमा noun beside अहं पठामि is the कर्म, not a second कर्ता.

        शेषे प्रथमः (१.४.१०८) lets a noun be the agent only of a प्रथमपुरुष
        verb. अहं already agrees with पठामि, so पुस्तकः cannot be that agent.
        पठ् takes its object in द्वितीया (कर्मणि द्वितीया २.३.२), and the
        masculine stem has no द्वितीया reading of पुस्तकः, so the printed
        case is wrong: पुस्तकं. A form that is already द्वितीया, including a
        neuter where प्रथमा and द्वितीया are the same word (अहं संस्कृतं
        पठामि), is left alone. Two nominatives with a third-person verb
        (रामः पिता आगच्छति) are apposition and are not this case.
        """
        if len(verb_indices) != 1:
            return []
        if any(t.text_slp1 in COORDINATING_PARTICLES for t in tokens):
            return []
        v_idx = verb_indices[0]
        v_tok = tokens[v_idx]
        finite = [
            vf for vf in v_tok.verb_readings
            if vf.lakara == Lakara.Lat
            and vf.prayoga == Prayoga.Kartari
            and vf.purusha in (Purusha.Uttama, Purusha.Madhyama)
        ]
        if not finite or not self._governs_accusative(v_tok):
            return []
        pronoun_ok = False
        extras = []
        for i, tok in enumerate(tokens):
            if i == v_idx or _is_avyaya_token(tok):
                continue
            hit = _pronoun_lookup(PRONOUN_MAP, tok.text_slp1)
            if hit is not None:
                purusha, vacana = hit
                if any(
                    vf.purusha == getattr(Purusha, purusha) and vf.vacana == getattr(Vacana, vacana)
                    for vf in finite
                ):
                    pronoun_ok = True
                continue
            top = self._faithful_top(tok)
            if not top:
                return []
            extras.append((i, tok, top, {e.vibhakti for e in top}))
        if not pronoun_ok or len(extras) != 1:
            return []
        index, tok, top, vibs = extras[0]
        if Vibhakti.Dvitiya in vibs:
            return []
        if not (vibs <= {Vibhakti.Prathama, Vibhakti.Sambodhana}):
            return []
        suggested_slp1 = self._case_form(top, Vibhakti.Dvitiya, surface_slp1=tok.text_slp1)
        if suggested_slp1 is None:
            return []
        suggested = transliterate(suggested_slp1, Scheme.Slp1, Scheme.Devanagari)
        if suggested.endswith("म्"):
            suggested = suggested[:-2] + "ं"
        if suggested == tok.text_deva:
            return []
        return [
            SyntaxIssue(
                token_index=index,
                token_text=tok.text_deva,
                issue_type="karaka_error",
                title="Object Case Error (कर्मकारक-विभक्ति-दोषः)",
                description=(
                    f"'{v_tok.text_deva}' is {finite[0].purusha.name.lower()}, so its agent is the "
                    f"pronoun, not '{tok.text_deva}'. The object of this verb stands in द्वितीया."
                ),
                suggested_text=suggested,
                rule_sutra="कर्मणि द्वितीया (२.३.२) / शेषे प्रथमः (१.४.१०८)",
            )
        ]

    def _tinanta_entries(self, tok) -> list:
        """Tinanta readings of the printed word, or of its spelling suggestion.

        ग्मयते is not a word. Its suggestion गम्यते is, and the lexicon
        records that form as कर्मणि. The case check has to see that prayoga
        even though the printed string itself is not in the lexicon.
        """
        lookup = getattr(tok, "kosha_lookup", None)
        if lookup is None:
            return []
        words = [tok.text_slp1]
        suggestion = getattr(tok, "suggestion", None)
        if suggestion:
            try:
                words.append(transliterate(suggestion, Scheme.Devanagari, Scheme.Slp1))
            except Exception:
                pass
        for word in words:
            tins = [e for e in lookup(word) if type(e).__name__.endswith("Tinanta")]
            if tins:
                return tins
        return []

    def _is_passive_only(self, tok) -> bool:
        """True when every tinanta reading is कर्मणि, with no कर्तरि reading.

        युध्यते is both कर्तरि and कर्मणि, so it is not this case.
        गम्यते and पूज्यते are कर्मणि only.
        """
        tins = self._tinanta_entries(tok)
        if not tins:
            return False
        names = []
        for entry in tins:
            prayoga = getattr(entry, "prayoga", None)
            names.append(str(getattr(prayoga, "name", prayoga)).lower())
        if any(name == "kartari" for name in names):
            return False
        return any("karma" in name for name in names)

    def _passive_object(self, tokens) -> list:
        """A द्वितीया object beside a कर्मणि verb is already expressed by the verb.

        अनभिहिते (२.३.१): a kāraka the verb itself expresses is not also
        given a vibhakti. कर्मणि प्रयोग puts the object in प्रथमा, so
        ग्रामं गम्यते is ग्रामः गम्यते. A neuter whose प्रथमा and द्वितीया
        are the same word, and a verb that also has a कर्तरि reading, are
        left alone.
        """
        if any(t.text_slp1 in COORDINATING_PARTICLES for t in tokens):
            return []
        passive = [i for i, tok in enumerate(tokens) if self._is_passive_only(tok)]
        if len(passive) != 1:
            return []
        v_idx = passive[0]
        v_tok = tokens[v_idx]
        candidates = []
        for i, tok in enumerate(tokens):
            if i == v_idx or _is_avyaya_token(tok):
                continue
            if _pronoun_lookup(PRONOUN_MAP, tok.text_slp1) is not None:
                continue
            top = self._faithful_top(tok)
            if not top:
                return []
            vibs = {e.vibhakti for e in top}
            if Vibhakti.Prathama in vibs or not (vibs <= {Vibhakti.Dvitiya}):
                continue
            candidates.append((i, tok, top))
        if len(candidates) != 1:
            return []
        index, tok, top = candidates[0]
        suggested_slp1 = self._case_form(top, Vibhakti.Prathama, surface_slp1=tok.text_slp1)
        if suggested_slp1 is None:
            return []
        suggested = transliterate(suggested_slp1, Scheme.Slp1, Scheme.Devanagari)
        if suggested == tok.text_deva:
            return []
        verb_shown = v_tok.suggestion or v_tok.text_deva
        return [
            SyntaxIssue(
                token_index=index,
                token_text=tok.text_deva,
                issue_type="karaka_error",
                title="Passive Object Case (कर्मणि-प्रथमा)",
                description=(
                    f"'{verb_shown}' is कर्मणि, so the object is already expressed by the verb. "
                    f"अनभिहिते puts '{tok.text_deva}' in प्रथमा, not द्वितीया."
                ),
                suggested_text=suggested,
                rule_sutra="अनभिहिते (२.३.१)",
            )
        ]

    def analyze_sentence(self, tokens: list) -> tuple[list[SyntaxIssue], list[SamasaAnalysis]]:
        """Analyzes a sequence of token results for syntactic/kāraka issues."""
        issues: list[SyntaxIssue] = []
        compounds: list[SamasaAnalysis] = []

        if not tokens:
            return issues, compounds

        # 1. Samāsa analysis for each token
        for i, t in enumerate(tokens):
            slp1 = t.text_slp1
            if slp1.endswith("s") or slp1.endswith("r"):
                slp1 = slp1[:-1] + "H"
            if slp1 in KNOWN_SAMASAS:
                compounds.append(KNOWN_SAMASAS[slp1])

        # 2. Extract verbs, nouns, pronouns, and upapadas.
        # A verb is primarily identified by a genuine Paninian derivation
        # match (verb_readings, from VerbGrammar) -- this covers every root
        # in the Dhatupatha, not a fixed list of surface forms. The old
        # string/list heuristic remains only as a fallback for lakaras
        # VerbGrammar does not index (it covers लट्-कर्तरि only).
        # अस्मद्युत्तमः (१.४.१०७) makes उत्तम पुरुष conditional on अस्मद् being
        # the कर्ता, and युष्मद्युपपदे ... मध्यमः (१.४.१०५) makes मध्यम
        # conditional on युष्मद्. With neither pronoun in the sentence, a
        # first- or second-person reading of a word that is also an ordinary
        # nominal is ruled out by those sūtras -- which is what भावः needs:
        # भावः is a genuine उत्तम-द्विवचन of भा (02.0046) as well as the common
        # noun, and the तिङन्त reading was winning and producing "the verb
        # 'भावः' is Uttama puruSha".
        has_uttama_madhyama_pronoun = any(
            (_pronoun_lookup(PRONOUN_MAP, t.text_slp1) or ("Prathama",))[0]
            in ("Uttama", "Madhyama")
            for t in tokens
        )

        verb_indices = []
        for i, t in enumerate(tokens):
            analysis_str = t.analysis or ""
            t_slp1 = t.text_slp1
            # सह, विना, नमः and the like are indeclinables that govern a case;
            # they are never the finite verb, however a verb root spells them
            # (सह् -> "सहामि" beside अहम्).
            if t_slp1 in UPAPADA_VIBHAKTI_MAP and _is_avyaya_token(t):
                continue
            if (
                t.verb_readings
                and not has_uttama_madhyama_pronoun
                and all(vf.purusha != Purusha.Prathama for vf in t.verb_readings)
                and self._has_basic_prathama_reading(t)
            ):
                continue
            # A Kṛdanta Subanta analysis string can contain "Lakara" (e.g.
            # PadaEntry.Subanta(..., lakara=Lakara.Lat)), which the old check
            # mis-classified as a finite verb.  The safe discriminator is the
            # Kosha itself: a token is a finite-verb candidate only if it has
            # at least one Tinanta entry in the Kosha, regardless of what the
            # analysis string says.
            has_tinanta_in_kosha = False
            _lookup = getattr(t, "kosha_lookup", None)
            if _lookup:
                _entries = _lookup(t.text_slp1)
                has_tinanta_in_kosha = any(
                    type(e).__name__.endswith("Tinanta") for e in _entries
                )
            if (
                t.verb_readings
                or "Tinanta" in analysis_str
                or "तिङन्त" in analysis_str
                or has_tinanta_in_kosha
                or t_slp1 in ["paWati", "gacCati", "pibati", "rakzati", "KAdati", "paSyati", "paWanti", "gacCanti", "pibanti", "rakzanti", "paWasi", "gacCasi", "paWAmi", "gacCAmi"]
            ):
                verb_indices.append(i)

        # An ambiguous verb candidate yields to an unambiguous one.
        #
        # The पुरुष filter above rules out उत्तम/मध्यम readings by sūtra
        # (१.४.१०७, १.४.१०५), but there is no sūtra that rules out a spurious
        # *प्रथम*-पुरुष reading, and प्रथम is where the damaging collisions sit:
        # भरतः is a proper noun and simultaneously a well-formed प्रथम-द्विवचन
        # of भृ, so in रामः लक्ष्मणः भरतः च गच्छन्ति the syntax layer took
        # भरतः for the verb, ignored the real verb गच्छन्ति, and asserted a
        # 🔴 subject-verb error against रामः.
        #
        # The information needed to resolve it is already in the Kosha and was
        # simply not being consulted for प्रथम readings: a real तिङन्त's only
        # nominal homographs are कृदन्त forms of its own root, whereas a noun
        # that collides with a paradigm cell has a Basic प्रातिपदिक entry. So
        # when the sentence contains a candidate with no independent nominal
        # identity, the candidates that *do* have one are not the verb.
        #
        # Conditioned on an unambiguous candidate existing, so nothing changes
        # for a sentence whose only verb is itself a homograph -- अस्ति and
        # भवति both carry Basic प्रथमा readings and must keep their verb
        # status, which is what बालिका पठन् अस्ति and a bare भवति depend on.
        # In a two-clause sentence this can cost a detection; it can never
        # manufacture an assertion, which is the ordering the project requires.
        if len(verb_indices) > 1:
            unambiguous = [i for i in verb_indices
                           if not self._has_basic_prathama_reading(tokens[i])]
            if unambiguous:
                verb_indices = unambiguous

        # 3. Kāraka & Verb-Argument Government Checking
        #
        # Deliberately narrow, per the conditions below. Previously each of
        # these checks asked only "is this argument in Ṣaṣṭhī?", so a wrong
        # case that was not genitive -- an object in Tṛtīyā, say -- was never
        # tested at all. The test is now "is the argument in the case this
        # root governs?", which covers every wrong case with one mechanism
        # while the gating keeps it from firing on real prose.
        for v_idx in verb_indices:
            v_tok = tokens[v_idx]
            v_slp1 = v_tok.text_slp1

            # Determine root/dhatu: prefer the root vidyut's own derivation
            # engine identified for this exact surface form over prefix
            # matching, which is wrong for any verb class with reduplication
            # or a guna/vrddhi-altered stem (e.g. ददाति from दा does not
            # start with "dA").
            requirements = []
            dhatu_clean = self._identify_dhatu_hint(v_tok.verb_readings, TRANSITIVE_DHATU_MAP, v_slp1)
            if dhatu_clean is None and "rakz" in v_slp1 and "rakz" in TRANSITIVE_DHATU_MAP:
                dhatu_clean = "rakz"
            if dhatu_clean and dhatu_clean in TRANSITIVE_DHATU_MAP:
                requirements.append((
                    Vibhakti.Dvitiya,
                    "Kāraka / Case Government Error (कर्मकारक-विभक्ति-दोषः)",
                    f"धातु '{TRANSITIVE_DHATU_MAP[dhatu_clean]}' is transitive (सकर्मक) and "
                    f"requires its direct object in Dvitiyā vibhakti (कर्मणि द्वितीया).",
                    "कर्मणि द्वितीया (२.३.२) / कर्तुरीप्सिततमं कर्म (१.४.४९)",
                ))

            caturthi_hint = self._identify_dhatu_hint(v_tok.verb_readings, CATURTHI_DHATU_MAP, v_slp1)
            if caturthi_hint:
                sutra, desc = CATURTHI_DHATU_MAP[caturthi_hint]
                requirements.append((
                    Vibhakti.Caturthi,
                    "Sampradāna Kāraka Error (सम्प्रदान-कारक-दोषः)", desc, sutra,
                ))

            trtiya_hint = self._identify_dhatu_hint(v_tok.verb_readings, TRTIYA_DHATU_MAP, v_slp1)
            if trtiya_hint:
                sutra, desc = TRTIYA_DHATU_MAP[trtiya_hint]
                requirements.append((
                    Vibhakti.Trtiya,
                    "Karaṇa Kāraka Error (करणकारक-विभक्ति-दोषः)", desc, sutra,
                ))

            panchami_hint = self._identify_dhatu_hint(v_tok.verb_readings, PANCHAMI_DHATU_MAP, v_slp1)
            if panchami_hint is None and "biBe" in v_slp1 and "BI" in PANCHAMI_DHATU_MAP:
                panchami_hint = "BI"
            if panchami_hint:
                sutra, desc = PANCHAMI_DHATU_MAP[panchami_hint]
                requirements.append((
                    Vibhakti.Panchami,
                    "Apādāna Kāraka Error (अपादान-कारक-दोषः)", desc, sutra,
                ))

            if not requirements:
                continue

            candidate = self._sole_argument_candidate(tokens, v_idx, verb_indices)
            if candidate is None:
                continue
            n_idx, n_tok, n_vibhaktis = candidate

            for required, title, desc, sutra in requirements:
                if required in n_vibhaktis:
                    continue   # a reading in the governed case exists; nothing to assert
                # A wrong case is only *confirmable* when the case actually
                # written cannot be a kāraka role of its own. Tṛtīyā can be
                # करण, Saptamī अधिकरण, Pañcamī अपादान -- all of which coexist
                # happily with the कर्म, so "बालकः कक्षायां पठति" has a
                # perfectly ordinary locative adjunct, not a miscased object.
                # Deciding whether such a nominal fills the कर्म slot or an
                # adjunct one is binding information morphology does not
                # carry. षष्ठी is the exception: शेषे षष्ठी (२.३.५०) defines it
                # as precisely the non-kāraka remainder, so a genitive
                # standing as a verb's only argument is a real defect.
                # षष्ठी is never itself a kāraka. For क्रीड् the complement is
                # करण, and a word that can only be read as पञ्चमी is not an
                # अपादान sitting beside some other argument: it is the
                # complement, in the wrong case. A locative (उद्याने क्रीडति)
                # still has a सप्तमी reading, so it is left alone.
                ablative_for_instrument = (
                    required == Vibhakti.Trtiya
                    and n_vibhaktis <= {Vibhakti.Panchami}
                )
                if not (n_vibhaktis <= NON_KARAKA_VIBHAKTIS or ablative_for_instrument):
                    continue
                suggested_slp1 = self._case_form(n_tok.nominal_entries, required, surface_slp1=n_tok.text_slp1)
                if suggested_slp1 is None:
                    continue   # no grammatically verified correction available
                found = "/".join(sorted(v.name for v in n_vibhaktis))
                issues.append(
                    SyntaxIssue(
                        token_index=n_idx,
                        token_text=n_tok.text_deva,
                        issue_type="karaka_error",
                        title=title,
                        description=f"{desc} '{n_tok.text_deva}' is in {found} vibhakti.",
                        suggested_text=transliterate(suggested_slp1, Scheme.Slp1, Scheme.Devanagari),
                        rule_sutra=sutra,
                    )
                )

        # 4. Upapada Vibhakti Checking (e.g. devasya namaH -> devAya namaH)
        #
        # This is where the case extension beyond षष्ठी is sound. An upapada
        # fixes the vibhakti of the word it governs outright -- नमः takes
        # चतुर्थी (२.३.२८), सह takes तृतीया (२.३.१९) -- and it governs the
        # word immediately beside it, not "some nominal in the clause". There
        # is no competing kāraka slot for an adjunct to occupy, so *any* case
        # other than the governed one is a confirmable error here, instead of
        # only षष्ठी as before. This covers instrumental and dative arguments.
        for i, t in enumerate(tokens):
            t_slp1 = t.text_slp1
            if t_slp1 not in UPAPADA_VIBHAKTI_MAP:
                continue
            req_name, sutra, desc = UPAPADA_VIBHAKTI_MAP[t_slp1]
            allowed = {getattr(Vibhakti, part) for part in req_name.split("_")}
            # The governed word stands before the upapada (शिवाय नमः, ग्रामं प्रति)
            # or, when the upapada opens the phrase, after it (नमः शिवाय).
            if i > 0:
                g_idx = i - 1
            elif len(tokens) > 1:
                g_idx = 1
            else:
                continue
            prev_tok = tokens[g_idx]
            if _is_avyaya_token(prev_tok):
                continue

            # A first- or second-person pronoun is not in the noun lexicon, but
            # its paradigm is closed: त्वं सह is wrong, त्वया सह is right.
            key = prev_tok.text_slp1
            pron = _PRONOUN_FORM_CASES.get(key[:-1] + "m" if key.endswith("M") else key)
            if pron is not None:
                person_number, cases = pron
                want = [a_.name for a_ in sorted(allowed, key=lambda x: x.name)]
                if cases & set(want):
                    continue
                fixed_forms = PRONOUN_PARADIGM[person_number].get(want[0])
                if not fixed_forms:
                    continue
                issues.append(
                    SyntaxIssue(
                        token_index=g_idx,
                        token_text=prev_tok.text_deva,
                        issue_type="upapada_error",
                        title="Upapada Vibhakti Error (उपपद-विभक्ति-दोषः)",
                        description=f"{desc}, but '{prev_tok.text_deva}' is in {'/'.join(sorted(cases))} vibhakti.",
                        suggested_text=transliterate(fixed_forms[0], Scheme.Slp1, Scheme.Devanagari),
                        rule_sutra=sutra,
                    )
                )
                continue

            prev_vibhaktis = {e.vibhakti for e in (self._faithful_top(prev_tok) or self._top_rank_entries(prev_tok))}
            if not prev_vibhaktis or prev_vibhaktis & allowed:
                continue   # unanalysed, or a reading in a governed case exists

            # Correct into the first governed case the word can actually be
            # derived in; where विना licenses several, any of them is right.
            own = self._faithful_top(prev_tok) or prev_tok.nominal_entries
            own_vacana = self._rank_nominal_entries(own)[0].vacana if own else None
            suggested_slp1 = next(
                (f for f in (self._case_form(own, v, own_vacana, surface_slp1=prev_tok.text_slp1)
                             for v in sorted(allowed, key=lambda x: x.name))
                 if f is not None),
                None,
            )
            if suggested_slp1 is None:
                continue
            found = "/".join(sorted(v.name for v in prev_vibhaktis))
            suggested = transliterate(suggested_slp1, Scheme.Slp1, Scheme.Devanagari)
            if suggested.endswith("म्"):
                suggested = suggested[:-2] + "ं"
            issues.append(
                SyntaxIssue(
                    token_index=g_idx,
                    token_text=prev_tok.text_deva,
                    issue_type="upapada_error",
                    title="Upapada Vibhakti Error (उपपद-विभक्ति-दोषः)",
                    description=f"{desc}, but '{prev_tok.text_deva}' is in {found} vibhakti.",
                    suggested_text=suggested,
                    rule_sutra=sutra,
                )
            )

        # A finding grounded in what the word *is* replaces a generic one on the
        # same token (फलस्य ददाति: not फलाय, but फलम्).
        try:
            frame_issues = self._frame_issues(tokens, verb_indices)
        except Exception:
            frame_issues = []   # an optional layer: never let it break a check
        for frame_issue in frame_issues:
            issues = [x for x in issues if x.token_index != frame_issue.token_index]
            issues.append(frame_issue)
        try:
            modifier_issues = self._modifier_agreement_issues(tokens, verb_indices)
        except Exception:
            modifier_issues = []   # an optional layer: never let it break a check
        for mod_issue in modifier_issues:
            issues = [x for x in issues if x.token_index != mod_issue.token_index]
            issues.append(mod_issue)
        for rule in EXTRA_RULES:
            try:
                extra = rule(self, tokens, verb_indices)
            except Exception:
                extra = []             # an optional layer: never let it break a check
            for extra_issue in extra:
                issues = [x for x in issues if x.token_index != extra_issue.token_index]
                issues.append(extra_issue)
        issues.extend(self._accusative_kartā(tokens, verb_indices))
        issues.extend(self._nominative_object(tokens, verb_indices))
        issues.extend(self._passive_object(tokens))

        # 5. Gender (liNga) agreement in bare nominal apposition ("sundaraH
        # bAlikA", "saH bAlikA asti"). Deliberately narrow: it only runs when
        # the sentence has no *action* verb governing an object (a real
        # action verb's object is frequently a neuter noun whose प्रथमा and
        # द्वितीया coincide, which would make this indistinguishable from a
        # genuine subject -- so outside a copula-only/verbless sentence,
        # liNga agreement between adjacent nominals cannot be judged safely
        # without also resolving kAraka roles, which risks exactly the false
        # positives this design otherwise avoids).
        has_action_verb = any(
            not (
                v.verb_readings
                and all(self._verb_grammar and self._verb_grammar.root_matches(vf.dhatu_code, "as") for vf in v.verb_readings)
            )
            for v in (tokens[i] for i in verb_indices)
        )
        # Coordinated nominals are list items, not विशेषण–विशेष्य, and list
        # members need not share liṅga: कक्षौ स्तनौ गलः पृष्ठं जघनम् ऊरू च
        # स्थानानि enumerates body parts across three genders and is correct.
        # The same local particle test used for the subject applies here.
        if not has_action_verb and not self._has_coordinated_subject(tokens, len(tokens)):
            copula_indices = set(verb_indices)
            # With more than two nominatives in a verbless clause, form cannot
            # say which two make one विशेषण–विशेष्य phrase and which are separate
            # predications: ...पणो दण्डः, शुल्कं मातुः, भोगः षोडशगुणः is "the fine
            # is ..., the fee is ..., the share is ...", and दण्डः / शुल्कं were
            # never one phrase. Nouns of different gender may stand as subject
            # and predicate (वेदाः प्रमाणम्), and the lexicon lists nearly every
            # a-stem in all three genders, so it cannot tell noun from adjective
            # either. A clash there is offered for review, not asserted.
            nominative_count = sum(
                1 for k, t in enumerate(tokens)
                if k not in copula_indices and not _is_avyaya_token(t) and self._prathama_lingas(t)
            )
            crowded_clause = nominative_count > 2
            for i in range(len(tokens) - 1):
                a = tokens[i]
                j = i + 1
                if j in copula_indices:   # skip over a copula between the two nominals
                    j += 1
                if j >= len(tokens) or j in copula_indices:
                    continue
                b = tokens[j]

                # An अव्यय has no liṅga to agree in. वा, केवलम् and the like
                # carry unrelated declinable homographs in the Kosha, which is
                # the whole reason "'वा' (Pum) does not agree with 'चूर्णं'"
                # was ever emitted.
                if _is_avyaya_token(a) or _is_avyaya_token(b):
                    continue

                # Never pair across a clause boundary. इति closes the clause it
                # follows, so ज्ञातव्यम् and इत्यर्थः are simply not in
                # apposition -- and इति frequently arrives fused to the next
                # word (इत्यर्थः), so the marker is looked for at the start of
                # the token, not only as a token of its own.
                if _starts_new_clause(b) or _starts_new_clause(a):
                    continue

                a_lingas = self._prathama_lingas(a)
                b_lingas = self._prathama_lingas(b)
                if not (a_lingas and b_lingas and not (a_lingas & b_lingas)):
                    continue

                # विशेषण and विशेष्य agree in liṅga, vacana *and* vibhakti
                # together (सरूपाणाम् ... they are समानाधिकरण). Both readings
                # are Prathama by construction here, so vacana is the part
                # still to check: मृदा/लिप्तं and भावा/व्याख्याताः differ in
                # number and were never in apposition to begin with.
                a_linga_amb, a_vacana_amb = self._prathama_ambiguity(a)
                b_linga_amb, b_vacana_amb = self._prathama_ambiguity(b)
                a_vacana = self._prathama_vacana(a)
                b_vacana = self._prathama_vacana(b)
                if a_vacana is not None and b_vacana is not None and a_vacana != b_vacana:
                    continue

                # A participle can serve as an adverbial modifier or head an
                # absolute construction (e.g. बालिका पठन् अस्ति is ambiguous:
                # पठन् may agree with बालिका OR be used adverbially).  Form
                # alone cannot resolve the ambiguity, so any clash that
                # involves a participle is offered for review, never asserted
                # as a confirmed error.  The predicate uses _top_rank_prathama
                # (Basic-preferred ranking) so genuine nouns with both Basic
                # and Krdanta readings are not mis-classified as participles.
                def _is_participle(tok):
                    top = self._top_rank_prathama(tok)
                    return (
                        bool(top)
                        and type(top[0].pratipadika_entry).__name__.endswith("Krdanta")
                    )

                participle_clash = _is_participle(a) or _is_participle(b)
                ambiguous_analysis = (a_linga_amb or b_linga_amb or a_vacana_amb or b_vacana_amb)
                severity = ("review" if (participle_clash or ambiguous_analysis or crowded_clause)
                            else "error")

                hedge = ""
                if crowded_clause and not (participle_clash or ambiguous_analysis):
                    hedge = (
                        "  The sentence has more than two nominatives, so these two may "
                        "be separate predications rather than one phrase; offered for "
                        "review rather than reported as a confirmed error."
                    )
                if participle_clash:
                    hedge = (
                        "  A participle may function adverbially or in an absolute "
                        "construction, so this is offered for review rather than "
                        "reported as a confirmed error."
                    )
                elif ambiguous_analysis:
                    hedge = (
                        "  The morphological analysis reports more than one possible "
                        "reading for at least one of these words, so this is offered "
                        "for review rather than reported as a confirmed error."
                    )

                issues.append(
                    SyntaxIssue(
                        token_index=i,
                        token_text=a.text_deva,
                        issue_type="agreement_error",
                        title="Gender Agreement Error (लिङ्ग-अन्वय-दोषः)",
                        description=(
                            f"'{a.text_deva}' ({'/'.join(sorted(a_lingas))}) does not agree in "
                            f"liNga with '{b.text_deva}' ({'/'.join(sorted(b_lingas))})."
                            + hedge
                        ),
                        suggested_text=None,
                        rule_sutra="विशेषणं विशेष्येण बहुलम् (विशेषण-विशेष्य-लिङ्ग-अन्वयः)",
                        severity=severity,
                    )
                )

        # 6. Subject-Verb Agreement Checking (Puruṣa & Vacana Anvaya)
        #
        # Primary path: both the subject's (puruSha, vacana) and the verb's
        # actual (puruSha, vacana) are read from real grammatical categories
        # -- vidyut.kosha's Subanta entries for the subject, VerbGrammar's
        # Paninian-derived tiNanta index for the verb -- and any mismatch's
        # correction is *derived* (Vyakarana on the verb's own dhatu), not
        # assembled by string surgery. This uniformly covers puruSha, vacana
        # and dvivacana in one mechanism instead of separate ad hoc branches.
        if tokens and verb_indices and not self._has_coordinated_subject(tokens, verb_indices[0]):
            first_verb_idx = verb_indices[0]
            v_tok = tokens[first_verb_idx]
            v_ana = v_tok.analysis or ""
            v_slp1 = v_tok.text_slp1

            # Identify subject candidate among preceding tokens: a known
            # pronoun, or a nominal with a genuine Prathama reading, falling
            # back to the surface-ending heuristic only when vidyut supplied
            # no structured reading at all for this token.
            subj_tok = None
            for idx in range(first_verb_idx):
                t = tokens[idx]
                t_slp1 = t.text_slp1
                t_ana = t.analysis or ""
                # An indeclinable has no vibhakti and cannot be the कर्ता.
                # Skipping it keeps looking rather than abandoning the search,
                # so a real subject sitting after a particle is still found.
                if _is_avyaya_token(t):
                    continue
                # A word whose number the analysis does not settle is not a
                # subject *candidate* at all -- it must not be selected and
                # then demoted. The -ए ending of an a-stem is Saptamī singular
                # and Prathamā dual at once, so ग्रामे in "ग्रामे गच्छति" is a
                # locative adjunct with an elided subject; picking it and
                # reporting "Subject 'ग्रामे' ... Dvi vacana" is wrong even at
                # review tier, because there is no subject-verb relation here
                # to have an opinion about. Skipping keeps the search going,
                # so a real subject later in the clause is still found.
                if self._vacana_is_undetermined(t):
                    continue
                # An adjective that stands before a noun qualifies it; the noun is
                # the subject. बुद्धिमान् बालिकाः पठन्ति has बालिकाः as its subject, and
                # the plural verb is right.
                if (
                    idx + 1 < first_verb_idx
                    and self._modifier_forms().get(self._frame_key(t_slp1))
                    and _pronoun_lookup(PRONOUN_MAP, t_slp1) is None
                    and any(m[0] == "adj" for m in self._modifier_forms().get(self._frame_key(t_slp1)))
                ):
                    continue
                if _pronoun_lookup(PRONOUN_MAP, t_slp1) is not None or self._has_vibhakti(t.nominal_entries, Vibhakti.Prathama):
                    subj_tok = t
                    break
                # Surface-ending fallback, for a subject vidyut gave no
                # structured reading for. Split in two, because the two halves
                # rest on completely different evidence.
                #
                # An analysis string that says प्रथमा came from a real
                # derivation, so it is usable whatever the token's status. A
                # bare *ending* is only a guess -- and on a word the lexicon
                # never confirmed it is a guess about a stem class that cannot
                # be checked. -आः is nominative **plural** for an ordinary
                # अ-stem (रामाः, बालकाः) but nominative **singular** for an
                # अस्-stem बहुव्रीहि (सुमनाः, महामोहावृतमनाः), and the two are
                # indistinguishable from the ending alone. Guessing plural
                # there produced "Subject 'महामोहावृतमनाः' is Bahu ... verb
                # 'अस्ति' is Eka", suggesting सन्ति -- which would corrupt a
                # correct sentence.
                #
                # Telling the classes apart was measured and does not work: a
                # scan for a known अस्-stem at the end of the token calls 6 of
                # 23 checkable -आः forms singular when the Kosha says plural
                # (सिराः, पुरुषाः, प्रत्ययाः ...), and requiring the match to
                # sit after a recognised prefix still gets 3 of 23 wrong while
                # no longer firing on महामोहावृतमनाः at all, whose prefix is
                # itself an unsegmentable compound. There is no signal to read
                # here, so the check declines instead of guessing: an
                # unconfirmed word falls through to the unrecognised-subject
                # rule below and abandons the search.
                surface_only = (
                    t_slp1.endswith("AH") or t_slp1.endswith("as") or t_slp1.endswith("aH")
                    or t_slp1.endswith("o") or t_slp1.endswith("An")
                )
                if not t.nominal_entries and (
                    "Prathama" in t_ana or "प्रथमा" in t_ana
                    or (surface_only and t.is_valid)
                ):
                    subj_tok = t
                    break

                # Reaching here means the token was passed over for a reason
                # the skips above do not cover -- and if it is also
                # *unrecognised*, the reason is that nothing is known about
                # it, not that it was ruled out. Those are opposite states and
                # must not share a behaviour: an अव्यय is disqualified, so the
                # search rightly continues past it, but an unanalysable word
                # may well *be* the कर्ता, so continuing past it silently
                # promotes the next nominal into a role it may not hold. In
                # रामलक्ष्मणौ वनं गच्छतः the unsegmentable द्वन्द्व is correctly
                # flagged ⚪, and the search then settled on वनं -- whose
                # neuter प्रथमा and द्वितीया are identical -- and asserted a 🔴
                # number error against the perfectly correct dual गच्छतः.
                # An unrecognised subject means no confident subject was
                # found, which suppresses the check rather than redirecting it.
                if not t.is_valid:
                    subj_tok = None
                    break

            if subj_tok:
                s_slp1 = subj_tok.text_slp1

                pronoun_hit = _pronoun_lookup(PRONOUN_MAP, s_slp1)
                if pronoun_hit is not None:
                    purusha_name, vacana_name = pronoun_hit
                    subj_purusha = getattr(Purusha, purusha_name)
                    subj_vacana = getattr(Vacana, vacana_name)
                else:
                    subj_purusha = Purusha.Prathama  # a nominal subject is always grammatically 3rd person
                    # The vacana must come from the *Prathama* reading. Taking
                    # the best-ranked reading over all cases picked up नरा's
                    # Tṛtīyā-singular homograph and then complained that
                    # पश्यन्ति was plural.
                    subj_vacana = self._prathama_vacana(subj_tok) or (
                        Vacana.Bahu if s_slp1.endswith("AH") or s_slp1 in ["te", "tAH", "tAni", "ete"] else Vacana.Eka
                    )

                # Only लट्-कर्तरि readings may drive the exact-match check and
                # the derived correction. Every other lakara/prayoga combination
                # keeps today's behaviour of falling through to the legacy
                # surface heuristic below: those readings have never been
                # validated against either eval set, and admitting them here
                # silently re-runs the lakara extension that was measured and
                # reverted once (DCS FP 8.5% -> 11.9%, gold 43/43 -> 42/43).
                # The filter is applied to the *branch condition* too, not just
                # to `agrees` -- checking `not v_tok.verb_readings` alone would
                # strand a non-लट् verb between both arms, gated out of the
                # exact-match path and never reaching the fallback.
                exact_readings = [
                    vf for vf in v_tok.verb_readings
                    if vf.lakara == Lakara.Lat and vf.prayoga == Prayoga.Kartari
                ]

                agrees = any(
                    vf.purusha == subj_purusha and vf.vacana == subj_vacana
                    for vf in exact_readings
                )

                # Same discipline as the liṅga check: assert only when the
                # subject's own analysis is unambiguous. A subject whose
                # Prathama reading is split across vacanas (नरा), or that has
                # no structured reading at all and was picked by the
                # surface-ending heuristic (महामोहावृतमनाः -- a -मनस् compound
                # whose singular ends -मनाः, which the "-AH means plural"
                # guess reads backwards), is not solid ground for a confirmed
                # कर्तृ-क्रिया error.
                subj_vacana_ambiguous = self._vacana_is_undetermined(subj_tok)
                if pronoun_hit is None and not subj_tok.nominal_entries:
                    subj_vacana_ambiguous = True
                agreement_severity = "review" if subj_vacana_ambiguous else "error"

                # A nominal is only ever the कर्ता of a प्रथम-पुरुष verb (शेषे
                # प्रथमः १.४.१०८). When every reading of the verb is उत्तम or
                # मध्यम, its कर्ता is an unstated अहम्/त्वम् -- and a nominal
                # whose Prathamā is spelled like its own Dvitīyā is then just
                # as well that verb's object. पितरौ नमामि ("I bow to my
                # parents") was being read as a dual subject and asserted
                # 🔴 against a perfectly correct नमामि. There is a reading
                # under which nothing is wrong, so nothing is reported.
                # रामः पठसि keeps its error: रामः has no Dvitīyā reading, so
                # it cannot be the object and can only be a mis-agreeing
                # subject.
                # A प्रथम-पुरुष verb allows the same reading, with its कर्ता simply
                # not written -- जलं पिबन्ति, "they drink water" -- but on much
                # narrower terms, because the verb's own person gives nothing
                # away here: a nominal subject is प्रथम too. Two conditions,
                # both needed:
                #
                #  * the subject is **neuter**, where प्रथमा and द्वितीया are
                #    identical by rule (स्वमोर्नपुंसकात् ७.१.२३). Reusing the
                #    general syncretism test instead cost five gold cases:
                #    बालकाः is also the द्वितीया बहुवचन of the *feminine* बालका,
                #    so an unrelated reading would have excused the real error
                #    in बालकाः पठति. A dual in -औ is syncretic too, but gold
                #    3-35 (बालकौ पठति) requires that to stay an error, so the
                #    licence is not extended to it.
                #  * the verb can take an object at all. पठ्/खाद्/पा can, so
                #    फलानि खादति is "he eats the fruits"; पत् cannot, so
                #    फलानि पतति keeps its number error.
                syncretic_subject = (pronoun_hit is None
                                     and self._prathama_is_also_dvitiya(subj_tok))
                non_prathama_verb = bool(v_tok.verb_readings) and all(
                    vf.purusha != Purusha.Prathama for vf in v_tok.verb_readings)
                top_prathama = self._top_rank_prathama(subj_tok)
                neuter_subject = bool(top_prathama) and all(
                    e.linga.name.lower().startswith("napum") for e in top_prathama)
                takes_an_object = self._identify_dhatu_hint(
                    v_tok.verb_readings, TRANSITIVE_DHATU_MAP, v_tok.text_slp1) is not None
                object_reading_available = syncretic_subject and (
                    non_prathama_verb or (neuter_subject and takes_an_object))

                if object_reading_available:
                    pass
                elif exact_readings and not agrees and self._later_agreeing_subject(
                        tokens, first_verb_idx, exact_readings, verb_indices):
                    # Word order is free: the कर्ता may follow the verb (मन्यन्ते
                    # इतरे जनाः, भजन्ते नीलमक्षिकाः). A nominative after the verb
                    # that agrees with it is a reading under which nothing is
                    # wrong, so the earlier mismatching word is not asserted.
                    pass
                elif exact_readings and not agrees and self._verb_grammar:
                    dhatu_code = exact_readings[0].dhatu_code
                    corrected = sorted(self._verb_grammar.suggest(
                        dhatu_code, subj_purusha, subj_vacana,
                        Lakara.Lat, Prayoga.Kartari,
                    ))
                    if corrected:
                        sug_verb_deva = transliterate(corrected[0], Scheme.Slp1, Scheme.Devanagari)
                        actual = exact_readings[0]
                        title, rule_sutra = _agreement_title_and_rule(subj_purusha, actual.purusha != subj_purusha)
                        issues.append(
                            SyntaxIssue(
                                token_index=first_verb_idx,
                                token_text=v_tok.text_deva,
                                issue_type="agreement_error",
                                title=title,
                                description=(
                                    f"Subject '{subj_tok.text_deva}' is {subj_purusha.name} puruSha, "
                                    f"{subj_vacana.name} vacana, but the verb '{v_tok.text_deva}' is "
                                    f"{actual.purusha.name} puruSha, {actual.vacana.name} vacana."
                                ),
                                suggested_text=sug_verb_deva,
                                rule_sutra=rule_sutra,
                                severity=agreement_severity,
                            )
                        )
                elif not exact_readings:
                    # Fallback for forms the exact-match path does not own:
                    # roots outside VerbGrammar's coverage, and any reading
                    # whose lakara/prayoga is not लट्-कर्तरि. The previous
                    # surface-heuristic checks, kept only as a net.
                    _legacy_agreement_fallback(issues, subj_tok, v_tok, first_verb_idx)

        return issues, compounds


def _agreement_title_and_rule(subj_purusha, is_person_mismatch: bool) -> tuple[str, str]:
    if subj_purusha == Purusha.Uttama:
        return ("Subject-Verb Agreement Error (उत्तमपुरुष-अन्वय-दोषः)", "अस्मद्युत्तमः (१.४.१०७)")
    if subj_purusha == Purusha.Madhyama:
        return ("Subject-Verb Agreement Error (मध्यमपुरुष-अन्वय-दोषः)",
                "युष्मद्युपपदे समानाधिकरणे स्थानिन्यपि मध्यमः (१.४.१०५)")
    return ("Subject-Verb Agreement Error (कर्तृ-क्रिया-अन्वय-दोषः)",
            "कर्तृ-क्रिया-वचनान्वय-नियमः (शेषे प्रथमः १.४.१०८ / तिङस्त्रीणि त्रीणि प्रथममध्यमोत्तमाः १.४.१०१)")


def _legacy_agreement_fallback(issues: list, subj_tok, v_tok, first_verb_idx: int) -> None:
    """Surface-heuristic agreement check, used only when neither the subject
    nor the verb carries a structured vidyut reading to check against."""
    s_slp1 = subj_tok.text_slp1
    s_ana = subj_tok.analysis or ""
    v_slp1 = v_tok.text_slp1
    v_ana = v_tok.analysis or ""

    pronoun_hit = _pronoun_lookup(PRONOUN_MAP, s_slp1)
    if pronoun_hit is not None:
        exp_purusha, exp_vacana = pronoun_hit
        if exp_purusha == "Uttama" and not ("Uttama" in v_ana or "उत्तम" in v_ana or v_slp1.endswith("Ami") or v_slp1.endswith("AvaH") or v_slp1.endswith("AmaH")):
            surf_stem = v_slp1[:-2] if v_slp1.endswith("ti") else v_slp1
            if surf_stem.endswith("a"):
                surf_stem = surf_stem[:-1]
            sug_verb_slp1 = surf_stem + ("Ami" if exp_vacana == "Eka" else "AvaH" if exp_vacana == "Dvi" else "AmaH")
            issues.append(SyntaxIssue(
                token_index=first_verb_idx, token_text=v_tok.text_deva, issue_type="agreement_error",
                title="Subject-Verb Agreement Error (उत्तमपुरुष-अन्वय-दोषः)",
                description=f"1st person subject '{subj_tok.text_deva}' (अस्मद्) requires Uttama Puruṣa verb (उत्तम पुरुष).",
                suggested_text=transliterate(sug_verb_slp1, Scheme.Slp1, Scheme.Devanagari),
                rule_sutra="अस्मद्युत्तमः (१.४.१०७)",
            ))
        elif exp_purusha == "Madhyama" and not ("Madhyama" in v_ana or "मध्यम" in v_ana or v_slp1.endswith("si") or v_slp1.endswith("TaH") or v_slp1.endswith("Ta")):
            surf_stem = v_slp1[:-2] if v_slp1.endswith("ti") else v_slp1
            sug_verb_slp1 = surf_stem + ("si" if exp_vacana == "Eka" else "TaH" if exp_vacana == "Dvi" else "Ta")
            issues.append(SyntaxIssue(
                token_index=first_verb_idx, token_text=v_tok.text_deva, issue_type="agreement_error",
                title="Subject-Verb Agreement Error (मध्यमपुरुष-अन्वय-दोषः)",
                description=f"2nd person subject '{subj_tok.text_deva}' (युष्मद्) requires Madhyama Puruṣa verb (मध्यम पुरुष).",
                suggested_text=transliterate(sug_verb_slp1, Scheme.Slp1, Scheme.Devanagari),
                rule_sutra="युष्मद्युपपदे समानाधिकरणे स्थानिन्यपि मध्यमः (१.४.१०५)",
            ))

    is_plural_subj = (
        "Bahu" in s_ana or "बहुवचन" in s_ana or s_slp1.endswith("AH")
        or s_slp1 in ["te", "tAH", "tAni", "ete", "vayam", "yUyam"]
    )
    if is_plural_subj and v_slp1.endswith("ti") and not v_slp1.endswith("nti"):
        sug_verb_slp1 = v_slp1[:-2] + "nti"
        issues.append(SyntaxIssue(
            token_index=first_verb_idx, token_text=v_tok.text_deva, issue_type="agreement_error",
            title="Number Agreement Error (वचन-अन्वय-दोषः)",
            description=f"Plural subject '{subj_tok.text_deva}' (बहुवचन) requires Bahuvacana verb.",
            suggested_text=transliterate(sug_verb_slp1, Scheme.Slp1, Scheme.Devanagari),
            rule_sutra="कर्तृ-क्रिया-वचनान्वय-नियमः (शेषे प्रथमः १.४.१०८ / तिङस्त्रीणि त्रीणि प्रथममध्यमोत्तमाः १.४.१०१)",
        ))
