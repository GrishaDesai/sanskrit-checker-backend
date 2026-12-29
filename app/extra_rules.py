"""Sentence-level rules that need a little knowledge beyond the word forms.

Each rule is a function ``rule(engine, tokens, verb_indices) -> list[SyntaxIssue]``
that takes the KarakaSyntaxEngine for its helpers. Every rule is deliberately
narrow and silent when anything about the sentence is in doubt: a missed error
is a gap, a false error is a broken promise. Rules never raise into a check;
the caller wraps them.
"""
from __future__ import annotations

from typing import Optional

from vidyut.lipi import Scheme, transliterate
from vidyut.prakriya import Lakara, Linga, Pada, Prayoga, Purusha, Vacana, Vibhakti

from app.declension import decline
from app.semantic_frames import GENDER_FIX, NOUN_CLASSES, STRICT_NEUTER


def _deva(slp1: str) -> str:
    out = transliterate(slp1, Scheme.Slp1, Scheme.Devanagari)
    return out[:-2] + "ं" if out.endswith("म्") else out


def _real_verbs(engine, tokens, verb_indices) -> list[int]:
    """Verb candidates that are not also nouns (फलानि, माता are not the verb)."""
    return [i for i in verb_indices if not engine._faithful_top(tokens[i])]


# ============================================================ tense and adverb
# A time adverb fixes the tense. ह्यः (yesterday) wants a past tense; श्वः
# (tomorrow) wants a future. A present tense beside श्वः is idiomatic ("near
# future") and is not touched.
_PAST_ADVERBS = {"hyaH", "parahyaH"}
_FUTURE_ADVERBS = {"SvaH", "paraSvaH"}
_PAST = {Lakara.Lan, Lakara.Lit, Lakara.Lun}
_FUTURE = {Lakara.Lrt, Lakara.Lrn, Lakara.Lut}


def tense_issues(engine, tokens, verb_indices) -> list:
    from app.karaka_syntax import SyntaxIssue

    real = _real_verbs(engine, tokens, verb_indices)
    if len(real) != 1:
        return []
    v_idx = real[0]
    v_tok = tokens[v_idx]
    past_adv = any(t.text_slp1 in _PAST_ADVERBS for t in tokens)
    future_adv = any(t.text_slp1 in _FUTURE_ADVERBS for t in tokens)
    if past_adv == future_adv:        # none, or both: nothing to say
        return []
    readings = [t for t in engine._tinanta_entries(v_tok)
                if getattr(t, "prayoga", None) == Prayoga.Kartari]
    if not readings:
        return []
    lakaras = {t.lakara for t in readings}
    if past_adv:
        bad = lakaras <= {Lakara.Lat, Lakara.Lrt, Lakara.Lrn, Lakara.Lut}
        target, need, adverb = Lakara.Lan, "past", "ह्यः"
    else:
        bad = lakaras <= _PAST
        target, need, adverb = Lakara.Lrt, "future", "श्वः"
    if not bad:
        return []

    reading = readings[0]
    dhatu = getattr(getattr(reading, "dhatu_entry", None), "dhatu", None)
    if dhatu is None:
        return []
    try:
        forms = {r.text for r in engine._vyakarana.derive(
            Pada.Tinanta(dhatu, Prayoga.Kartari, target, reading.purusha, reading.vacana))}
    except Exception:
        return []
    if not forms:
        return []
    return [SyntaxIssue(
        token_index=v_idx,
        token_text=v_tok.text_deva,
        issue_type="agreement_error",
        title="Tense Error (लकार-दोषः)",
        description=(
            f"'{adverb}' places the action in the {need}, but '{v_tok.text_deva}' is not a {need} tense."
        ),
        suggested_text=_deva(sorted(forms, key=lambda f: (f.endswith('d'), f))[0]),
        rule_sutra=("अनद्यतने लङ् (३.२.१११)" if past_adv else "अनद्यतने लुट् / भविष्यति गम्यादयः (३.३.३)"),
    )]


# ================================================================== numerals
# एक, द्वि, त्रि, चतुर् agree with their noun in gender, case and number; पञ्च and
# above have no gender and are not checked. Every nominative and accusative
# form is derived by vidyut, never listed by hand. A neuter accusative is by
# rule the same as the nominative (स्वमोर्नपुंसकात् ७.१.२३, जश्शसोः शिः ७.१.२०), so
# it is taken from the nominative (vidyut derives त्रि's as triRi, not trIRi).
_NUMBER_OF = {"eka": Vacana.Eka, "dvi": Vacana.Dvi, "tri": Vacana.Bahu, "catur": Vacana.Bahu}
_NUMBER_WORD = {Vacana.Eka: "singular", Vacana.Dvi: "dual", Vacana.Bahu: "plural"}
_CASES = (Vibhakti.Prathama, Vibhakti.Dvitiya)

# family -> {(linga, vibhakti, vacana): form}
_NUMERAL_FORMS: dict[str, dict[tuple[Linga, Vibhakti, Vacana], str]] = {}
# form -> (family, {(linga, vibhakti, vacana)})
_NUMERALS: dict[str, tuple[str, set[tuple[Linga, Vibhakti, Vacana]]]] = {}
for _family, _number in _NUMBER_OF.items():
    _table = _NUMERAL_FORMS.setdefault(_family, {})
    for _g in (Linga.Pum, Linga.Stri, Linga.Napumsaka):
        for _v in _CASES:
            _src = Vibhakti.Prathama if _g == Linga.Napumsaka else _v
            for _form in sorted(decline(_family, _g, _src, _number)):
                _table.setdefault((_g, _v, _number), _form)
                _NUMERALS.setdefault(_form, (_family, set()))[1].add((_g, _v, _number))


def _any_reading_agrees(tok, cells) -> bool:
    """True if any nominal reading of tok, participles included, fits a numeral cell.

    Silence needs only one agreeing reading: पर्याप्तम् beside एकम् is a participle
    ("sufficient"), and a participle agrees with a numeral like any adjective.
    """
    for entry in tok.nominal_entries:
        vibhakti = Vibhakti.Prathama if entry.vibhakti == Vibhakti.Sambodhana else entry.vibhakti
        if (entry.linga, vibhakti, entry.vacana) in cells:
            return True
    return False


def _case_readings(engine, tok) -> set:
    """(linga, vibhakti, vacana) of tok read as a noun in the nominative or accusative."""
    return {r for r in engine._noun_readings(tok) if r[1] in _CASES}


def numeral_issues(engine, tokens, verb_indices) -> list:
    from app.karaka_syntax import SyntaxIssue

    issues = []
    for i in range(len(tokens) - 1):
        tok, noun = tokens[i], tokens[i + 1]
        key = engine._frame_key(tok.text_slp1)
        if key not in _NUMERALS:
            continue
        family, cells = _NUMERALS[key]

        # The numeral may follow its noun (गुणास् त्रयः, फलानि त्रीणि). If the word
        # before it already agrees with it, that word can be its head, and the
        # word after says nothing about the numeral (गुणास् त्रयः किम् ...).
        prev = tokens[i - 1] if i > 0 else None
        if prev is not None and _any_reading_agrees(prev, cells):
            continue
        # Nor is there a clash if any reading of the next word agrees with it.
        if _any_reading_agrees(noun, cells):
            continue
        # A numeral beside another numeral is one item of a list (त्रीणि चत्वारि पञ्च
        # च, "three, four or five"); the word next to it is not its noun.
        if (prev is not None and engine._frame_key(prev.text_slp1) in _NUMERALS) or \
                engine._frame_key(noun.text_slp1) in _NUMERALS:
            continue

        # A neuter noun written in a masculine ending (फलाः for फलानि): the noun is the
        # wrong word, whatever the numeral says. Only for stems whose true
        # gender the curated table knows.
        surface = engine._frame_key(noun.text_slp1)
        mis = None
        for ending, number_ in (("AH", Vacana.Bahu), ("aH", Vacana.Eka)):
            if surface.endswith(ending):
                stem = surface[: -len(ending)] + "a"
                true = GENDER_FIX.get(stem)
                if true and Linga.Pum not in true:
                    mis = (stem, true, number_)
                break
        if mis is not None:
            stem, true, number_ = mis
            number = _NUMBER_OF[family]
            want = sorted(true & {g for g, _, n in cells if n == number}, key=lambda g: g.name)
            fixed = decline(stem, want[0], Vibhakti.Prathama, number) if want else set()
            if fixed:
                issues.append(SyntaxIssue(
                    token_index=i + 1, token_text=noun.text_deva, issue_type="agreement_error",
                    title="Numeral Agreement Error (संख्यावाचक-अन्वय-दोषः)",
                    description=(f"'{noun.text_deva}' is a masculine form of a neuter noun; beside "
                                 f"'{tok.text_deva}' it must be '{_deva(sorted(fixed)[0])}'."),
                    suggested_text=_deva(sorted(fixed)[0]),
                    rule_sutra="संख्यावाचकानां विशेष्येण लिङ्गवचनान्वयः",
                ))
                continue

        reads = _case_readings(engine, noun)
        if reads:
            if reads & cells:
                continue
            # Give the numeral the noun's gender and case; its own number stands.
            number = _NUMBER_OF[family]
            slots = sorted({(g, v) for g, v, _ in reads},
                           key=lambda gv: (gv[0].name, gv[1] != Vibhakti.Prathama))
            form = next((_NUMERAL_FORMS[family][(g, v, number)] for g, v in slots
                         if (g, v, number) in _NUMERAL_FORMS[family]), None)
            if not form or _deva(form) == tok.text_deva:
                continue
            noun_numbers = {n for _, _, n in reads}
            why = (
                f"'{tok.text_deva}' is {_NUMBER_WORD[number]}, but '{noun.text_deva}' is "
                f"{'/'.join(sorted(_NUMBER_WORD[n] for n in noun_numbers))}; they must agree in gender, case and number."
                if number not in noun_numbers
                else f"'{tok.text_deva}' must take the gender of '{noun.text_deva}'."
            )
            issues.append(SyntaxIssue(
                token_index=i, token_text=tok.text_deva, issue_type="agreement_error",
                title="Numeral Agreement Error (संख्यावाचक-अन्वय-दोषः)",
                description=why, suggested_text=_deva(form),
                rule_sutra="संख्यावाचकानां विशेष्येण लिङ्गवचनान्वयः",
            ))
            continue

        # No gender-faithful reading at all: the noun is in a gender its stem
        # does not have (फलाः for the neuter फल). If the numeral's gender is the
        # stem's real one, the noun is the wrong word.
        number = _NUMBER_OF[family]
        cell_genders = {g for g, _, n in cells if n == number}
        for entry in noun.nominal_entries:
            stem = getattr(entry.pratipadika_entry, "lemma", None)
            true = GENDER_FIX.get(stem)
            if not true or entry.vibhakti not in (Vibhakti.Prathama, Vibhakti.Dvitiya, Vibhakti.Sambodhana):
                continue
            want = sorted(true & cell_genders, key=lambda g: g.name)
            if not want:
                continue
            fixed = decline(stem, want[0], Vibhakti.Prathama, number)
            if fixed:
                issues.append(SyntaxIssue(
                    token_index=i + 1, token_text=noun.text_deva, issue_type="agreement_error",
                    title="Numeral Agreement Error (संख्यावाचक-अन्वय-दोषः)",
                    description=(f"'{noun.text_deva}' is not a form of this noun in the gender "
                                 f"'{tok.text_deva}' requires."),
                    suggested_text=_deva(sorted(fixed)[0]),
                    rule_sutra="संख्यावाचकानां विशेष्येण लिङ्गवचनान्वयः",
                ))
                break
    return issues


# ============================================================ agent in the wrong case
_AGENT_CLASSES = ("person", "venerable")
_OBJECT_CLASSES = ("readable", "edible", "gift")


def subject_slot_issues(engine, tokens, verb_indices) -> list:
    """An active verb with no subject, and a person in the wrong case where it should be.

    रामेण फलम् खादति, फलम् बालकेन खादति, रामम् फलम् खादति: the sentence has an
    active verb and an object, but the one person in it is तृतीया or द्वितीया, so
    nothing is left to be the कर्ता. Silent unless every part is certain:
    one active third-person verb, a thing of the kind the verb takes, exactly
    one person, and no word that could itself be a subject.
    """
    from app.karaka_syntax import (
        PRONOUN_MAP, SyntaxIssue, UPAPADA_VIBHAKTI_MAP, _is_avyaya_token, _pronoun_lookup,
    )

    real = _real_verbs(engine, tokens, verb_indices)
    if len(real) != 1 or engine._has_absolutive(tokens):
        return []
    v_idx = real[0]
    v_tok = tokens[v_idx]
    readings = v_tok.verb_readings
    if not readings or any(
        vf.prayoga != Prayoga.Kartari or vf.purusha != Purusha.Prathama for vf in readings
    ):
        return []
    # सह, विना and the like turn a तृतीया into "with X": a different sentence.
    if any(t.text_slp1 in UPAPADA_VIBHAKTI_MAP for t in tokens):
        return []

    thing_forms: dict[str, list] = {}
    for cls in _OBJECT_CLASSES:
        for form, items in engine._frame_forms(cls).items():
            thing_forms.setdefault(form, []).extend(items)
    agent_forms: dict[str, list] = {}
    for cls in _AGENT_CLASSES:
        for form, items in engine._frame_forms(cls).items():
            agent_forms.setdefault(form, []).extend(items)

    things, agents = [], []
    for i, t in enumerate(tokens):
        if i == v_idx:
            continue
        key = engine._frame_key(t.text_slp1)
        if key in thing_forms:
            things.append(i)
        elif key in agent_forms:
            agents.append(i)
    if len(things) != 1 or len(agents) != 1:
        return []
    a_idx, th_idx = agents[0], things[0]
    agent = tokens[a_idx]

    # Nothing else may be a subject.
    for i, t in enumerate(tokens):
        if i in (v_idx, a_idx, th_idx) or _is_avyaya_token(t):
            continue
        if _pronoun_lookup(PRONOUN_MAP, t.text_slp1) is not None:
            return []
        if any(r[1] == Vibhakti.Prathama for r in engine._noun_readings(t)):
            return []
        return []                       # an unknown extra word: do not guess
    # The thing must not itself be a masculine/feminine nominative subject.
    if any(r[1] == Vibhakti.Prathama and r[0] != Linga.Napumsaka
           for r in engine._noun_readings(tokens[th_idx])):
        return []

    readings_a = agent_forms[engine._frame_key(agent.text_slp1)]
    cases = {c for _, c, _ in readings_a}
    if not (cases <= {Vibhakti.Trtiya} or cases <= {Vibhakti.Dvitiya}):
        return []
    kosha = {e.vibhakti for e in engine._faithful_top(agent)} - {Vibhakti.Sambodhana}
    if kosha and not kosha <= cases:
        return []
    stem, _, vacana = readings_a[0]
    linga = (NOUN_CLASSES["person"].get(stem) or NOUN_CLASSES["venerable"].get(stem))
    fixed = decline(stem, linga, Vibhakti.Prathama, vacana)
    if not fixed:
        return []
    suggestion = sorted(fixed)[0]
    found = "Tṛtīyā" if cases <= {Vibhakti.Trtiya} else "Dvitīyā"
    return [SyntaxIssue(
        token_index=a_idx, token_text=agent.text_deva, issue_type="karaka_error",
        title="Kartṛ Case Error (कर्तृ-विभक्ति-दोषः)",
        description=(
            f"'{v_tok.text_deva}' is active (कर्तरि), so its agent stands in Prathamā, "
            f"but '{agent.text_deva}' is in {found} vibhakti and nothing else can be the subject."
        ),
        suggested_text=_deva(suggestion),
        rule_sutra="उक्ते कर्तरि प्रथमा / प्रातिपदिकार्थलिङ्गपरिमाणवचनमात्रे प्रथमा (२.३.४६)",
    )]


# ================================================================ bare-stem subject
def bare_subject_issues(engine, tokens, verb_indices) -> list:
    """A subject written as a bare stem: बालक पठति for बालकः पठति.

    The nominative of an a-stem noun ends in a visarga. A bare -अ word beside
    a third-person verb, with no other subject and no vocative marker, has lost it.
    """
    from app.karaka_syntax import (
        PRONOUN_MAP, SyntaxIssue, _is_avyaya_token, _pronoun_lookup,
    )

    real = _real_verbs(engine, tokens, verb_indices)
    if len(real) != 1:
        return []
    v_idx = real[0]
    v_tok = tokens[v_idx]
    readings = v_tok.verb_readings
    if not readings or any(vf.purusha != Purusha.Prathama or vf.prayoga != Prayoga.Kartari for vf in readings):
        return []
    if any(t.text_slp1 in {"he", "Bo", "are", "ayi"} for t in tokens):
        return []                        # a vocative is announced
    candidates = []
    for i, t in enumerate(tokens):
        if i == v_idx or _is_avyaya_token(t):
            continue
        if _pronoun_lookup(PRONOUN_MAP, t.text_slp1) is not None:
            return []                    # a pronoun subject is present
        reads = engine._noun_readings(t)
        if any(r[1] == Vibhakti.Prathama for r in reads if not t.text_slp1.endswith("a")):
            return []                    # a real nominative is present
        if t.text_slp1.endswith("a") and reads:
            candidates.append(i)
        elif reads:
            return []                    # some other noun: not a bare-subject sentence
    if len(candidates) != 1:
        return []
    c_idx = candidates[0]
    tok = tokens[c_idx]
    # Only a masculine a-stem: its nominative is stem + visarga, derivable.
    stems = {getattr(e.pratipadika_entry, "lemma", None) for e in tok.nominal_entries}
    stems.discard(None)
    if tok.text_slp1 not in stems:
        return []
    stem = tok.text_slp1
    lingas = GENDER_FIX.get(stem)
    if lingas != frozenset({Linga.Pum}):
        # fall back to the lexicon when the curated table does not know the word
        kosha = {getattr(e.pratipadika_entry, "lingas", None) and tuple(e.pratipadika_entry.lingas)
                 for e in tok.nominal_entries}
        flat = {l for t in kosha if t for l in t}
        if flat != {Linga.Pum}:
            return []
    fixed = decline(stem, Linga.Pum, Vibhakti.Prathama, Vacana.Eka)
    if not fixed:
        return []
    return [SyntaxIssue(
        token_index=c_idx, token_text=tok.text_deva, issue_type="agreement_error",
        title="Missing Visarga (विसर्ग-लोप-दोषः)",
        description=(
            f"'{tok.text_deva}' stands as the subject of '{v_tok.text_deva}' but is a bare stem; "
            f"the nominative singular ends in a visarga."
        ),
        suggested_text=_deva(sorted(fixed)[0]),
        rule_sutra="स्वौजसमौट्छष्टाभ्याम्भिस्ङेभ्याम्भ्यस्ङसिभ्याम्भ्यस्ङसोसाम्ङ्योस्सुप् (४.१.२) / प्रथमा",
    )]


# ======================================================= neuter noun, masculine ending
_MASC_TO_NEUTER = (
    # printed ending, stem ending restored, (vibhakti, vacana) the fix is declined in
    ("aH", Vacana.Eka),
    ("AH", Vacana.Bahu),
)


def misgendered_noun_issues(engine, tokens, verb_indices) -> list:
    """वनः for वनम्, फलाः for फलानि: a neuter noun given a masculine ending.

    Only for the nouns in STRICT_NEUTER, which have no masculine use. The lexicon
    accepts such a form because the same letters are a real masculine word of a
    different stem, so the word looks fine on its own.
    """
    from app.karaka_syntax import SyntaxIssue

    issues = []
    for i, tok in enumerate(tokens):
        key = engine._frame_key(tok.text_slp1)
        for ending, vacana in _MASC_TO_NEUTER:
            if not key.endswith(ending) or len(key) <= len(ending) + 1:
                continue
            stem = key[: -len(ending)] + "a"
            if stem not in STRICT_NEUTER:
                continue
            # The word must not be something else: if it has a reading in the
            # stem's real gender (it cannot, by construction) or is a verb form, leave it.
            if engine._faithful_top(tok):
                continue
            fixed = decline(stem, Linga.Napumsaka, Vibhakti.Prathama, vacana)
            if not fixed:
                continue
            issues.append(SyntaxIssue(
                token_index=i, token_text=tok.text_deva, issue_type="agreement_error",
                title="Gender Error (लिङ्ग-दोषः)",
                description=(f"'{tok.text_deva}' is a masculine form, but the noun "
                             f"{_deva(stem)} is neuter."),
                suggested_text=_deva(sorted(fixed)[0]),
                rule_sutra="लिङ्गानुशासनम् (नपुंसकलिङ्गः)",
            ))
            break
    return issues


ALL_RULES = (tense_issues, numeral_issues, subject_slot_issues, bare_subject_issues,
             misgendered_noun_issues)
