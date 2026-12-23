"""Model-independent abstention for consumers that require memory-only answers."""
from collections.abc import Mapping


def memory_only_route(recall: Mapping) -> dict[str, str]:
    """Route verified recall results before prompting a model.

    Keep data absence, truncation and unresolved conflicts distinct. A
    generate result is not a guarantee of relevance or output grounding.
    """
    if recall.get("mode") not in {"dsl","hybrid"} or not isinstance(recall.get("memories"), list):
        return {"action":"abstain","reason":"unusable_evidence"}
    if recall.get("conflicts_omitted") is True:
        return {"action":"abstain","reason":"conflict_withheld"}
    if recall.get("conflicts"):
        return {"action":"report_conflict","reason":"unresolved_evidence"}
    if not recall["memories"]:
        return {"action":"abstain","reason":"budget_limited" if recall.get("budget_limited") is True
                else "no_relevant_memory"}
    return {"action":"generate","reason":"evidence_present"}
