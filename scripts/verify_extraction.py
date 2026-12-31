"""Conservative agreement checks for two independent extraction passes."""
from difflib import SequenceMatcher


def key(value):
    return " ".join(str(value or "").casefold().split())


def list_matches(left, right):
    if (left["compilation_type"] != right["compilation_type"]
            or key(left["speaker"]) != key(right["speaker"])
            or len(left["items"]) != len(right["items"])):
        return False
    a, b = key(left["topic"]), key(right["topic"])
    if a != b and SequenceMatcher(None, a, b).ratio() < 0.65:
        return False
    return all(
        key(x["name"]) == key(y["name"])
        and abs(x["timestamp_s"] - y["timestamp_s"]) <= 120
        for x, y in zip(left["items"], right["items"])
    )


def reconcile(first_type, first_roster, first_lists, second_type, second_roster, second_lists,
              rejected_first=0, rejected_second=0):
    """Return only corroborated speakers and lists. Never infer an attribution."""
    second_names = {key(s["name"]) for s in second_roster}
    roster = [s for s in first_roster if key(s["name"]) in second_names]
    confirmed_names = {key(s["name"]) for s in roster}
    available = set(range(len(second_lists)))
    lists = []
    for item in first_lists:
        if key(item["speaker"]) not in confirmed_names:
            continue
        match = next((i for i in sorted(available) if list_matches(item, second_lists[i])), None)
        if match is not None:
            lists.append(item)
            available.remove(match)
    episode_type = first_type if first_type == second_type else "uncertain"
    if episode_type == "other":
        # Non-podcast uploads must never contribute lists to the dashboard.
        lists = []
    disagreement = (
        episode_type == "uncertain"
        or rejected_first > 0 or rejected_second > 0
        or len(roster) != len(first_roster) or len(roster) != len(second_roster)
        or (episode_type == "podcast" and (
            not roster or len(lists) != len(first_lists) or bool(available)
        ))
    )
    return episode_type, roster, lists, disagreement
