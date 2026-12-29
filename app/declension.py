"""One place that declines a noun stem, with vidyut's quirks corrected.

vidyut's Vyakarana is the source of truth for declension, but it does not drop
the case ending of a feminine nominative or vocative singular: it returns
तीक्ष्णाः for तीक्ष्णा and सुन्दरीः for सुन्दरी, the visarga left over from the सु it
failed to delete. Every feminine -आ / -ई / -ऊ stem is affected. The correction
is applied here, once, so nothing else has to know about it.
"""
from __future__ import annotations

from vidyut.prakriya import Linga, Pada, Pratipadika, Vacana, Vibhakti, Vyakarana

_vyakarana = Vyakarana()

# Final vowels whose nominative singular is bare in the feminine.
_FEMININE_BARE = ("A", "I", "U")


def decline(stem: str, linga: Linga, vibhakti: Vibhakti, vacana: Vacana) -> set[str]:
    """Every form vidyut derives for this stem, in SLP1; empty if it cannot."""
    # A bare feminine -आ stem is declined by vidyut as if the आ were the end of a
    # verb root (सीता -> सीते for सीतायै). The stem without its आ, in the feminine,
    # is how it adds the feminine marker itself, and every form then comes out right.
    if linga == Linga.Stri and len(stem) > 1 and stem.endswith("A"):
        stem = stem[:-1] + "a"
    try:
        forms = {
            r.text for r in _vyakarana.derive(
                Pada.Subanta(
                    pratipadika=Pratipadika.basic(stem),
                    linga=linga, vibhakti=vibhakti, vacana=vacana,
                )
            )
        }
    except Exception:
        return set()
    if (
        linga == Linga.Stri
        and vacana == Vacana.Eka
        and vibhakti in (Vibhakti.Prathama, Vibhakti.Sambodhana)
    ):
        forms = {
            f[:-1] if len(f) > 1 and f.endswith("H") and f[-2] in _FEMININE_BARE else f
            for f in forms
        }
    return forms
