"""Rank only current questions visible to this caller."""

import re
from collections import Counter
from math import log

STOP = {
    "a",
    "an",
    "the",
    "how",
    "is",
    "are",
    "can",
    "do",
    "does",
    "i",
    "my",
    "we",
    "you",
    "to",
    "for",
    "in",
    "on",
    "of",
    "what",
    "when",
    "where",
    "about",
    "please",
    "tell",
    "me",
    "your",
    "there",
    "get",
    "available",
    "have",
    "with",
}
ALIASES = {
    "duration": "long",
    "length": "long",
    "minutes": "long",
    "rescheduling": "reschedule",
    "move": "reschedule",
    "moving": "reschedule",
    "postpone": "reschedule",
    "rescheduled": "reschedule",
    "programme": "program",
    "paused": "pause",
    "pausing": "pause",
    "changing": "change",
    "switch": "change",
    "holidays": "break",
    "holiday": "break",
    "fees": "payment",
    "pay": "payment",
    "timings": "hours",
    "privacy": "protected",
    "escalate": "escalation",
    "missed": "miss",
    "misses": "miss",
    "reschedules": "reschedule",
    "refunds": "refund",
    "reimbursement": "refund",
    "renewal": "retention",
}


def terms(text):
    words = re.findall("[a-z0-9]+", text.casefold())
    return {ALIASES.get(w, w.removesuffix("s")) for w in words if w not in STOP}


def search(rows, role, query):
    latest = {}
    for row in rows:
        if row["audience"] == "all" or (
            role == "coach" and row["audience"] == "internal"
        ):
            key = " ".join(row["question"].casefold().split())
            if key not in latest or row["updated_at"] > latest[key]["updated_at"]:
                latest[key] = row

    documents = [(row, terms(row["question"])) for row in latest.values()]
    counts = Counter(word for _, words in documents for word in words)
    # Binary term frequency with inverse document frequency for short questions.
    weights = {
        word: 1 + log((1 + len(documents)) / (1 + n)) for word, n in counts.items()
    }
    wanted = terms(query)
    ranked = []
    for row, words in documents:
        hits = words & wanted
        if not hits or len(hits) * 2 < len(wanted):
            continue
        if len(wanted) > 1 and hits <= {
            "mentor",
            "session",
            "program",
            "coach",
            "student",
            "parent",
            "discount",
        }:
            continue
        if (
            len(hits) == 1
            and wanted - words
            and any(w not in counts for w in wanted - words)
        ):
            continue
        score = sum(weights[w] for w in sorted(hits)) / sum(
            weights.get(w, 1) for w in sorted(words | wanted)
        )
        if score >= 0.18:
            ranked.append((score, row))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["faq_id"]))
    return [
        {
            "faq_id": r["faq_id"],
            "question": r["question"],
            "answer": r["answer"],
            "updated_at": r["updated_at"],
        }
        for _, r in ranked
    ]
