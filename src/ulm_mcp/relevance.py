"""Conservative first-pass eligibility gates; ranking scores are not probabilities."""
import math

NOMIC_SPACE = "nomic-v1.5:matryoshka-256:"


def passes_direct_gate(space: str, cosine: float, overlap: int) -> bool:
    """Reject weak Nomic candidates before ranking, not after graph expansion.

    Word overlap can support a candidate but is not mandatory for semantic
    paraphrases. These are development thresholds, not a proof of relevance
    or a promise to detect every out-of-domain question.
    """
    if not math.isfinite(cosine):
        return False
    if not space.startswith(NOMIC_SPACE):
        return cosine >= .25
    return cosine >= (.45 if overlap else .55)
