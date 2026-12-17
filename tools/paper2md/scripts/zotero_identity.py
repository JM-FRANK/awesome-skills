"""Conservative paper identity matching; formatting is not publication identity."""

import html
import json
import re
import unicodedata


def title_key(value):
    text = html.unescape(re.sub(r"<[^>]+>", "", str(value)))
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[‐‑‒–—−-]", " ", text)
    text = re.sub(r"\s*([():,;])\s*", r"\1", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(". ")


def arxiv_id(record):
    text = " ".join(str(record.get(k, "")) for k in ("archiveID", "archive-id", "url", "DOI", "doi", "extra"))
    match = re.search(r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(v\d+)?", text, re.I)
    return (match[1].casefold(), (match[2] or "").casefold()) if match else ("", "")


class IdentityReview(ValueError):
    def __init__(self, metadata, candidates):
        self.review = {"incoming": metadata,
                       "candidates": [{k: item.get(k) for k in
                                       ("key", "title", "date", "year", "itemType", "DOI", "archiveID", "url", "creators",
                                        "publicationTitle", "proceedingsTitle", "repository", "extra")}
                                      for item in candidates]}
        super().__init__("identity-review: " + json.dumps(self.review, ensure_ascii=False))


def reviewed_lookup(client, metadata, decision=None):
    if decision is not None:
        if not isinstance(decision, dict) or decision.get("incoming") != metadata:
            raise ValueError("identity decision is stale; review the current metadata")
        if not isinstance(decision.get("reason"), str) or not decision["reason"].strip():
            raise ValueError("identity decision requires a short evidence reason")
    try:
        matches = client.find_items(metadata)
        if len(matches) > 1:
            raise IdentityReview(metadata, matches)
        if decision is not None:
            if decision.get("reuse"):
                if len(matches) != 1 or matches[0].get("key") != decision["reuse"] or decision.get("separate"):
                    raise ValueError("identity candidates changed; review again before writing")
            elif decision.get("separate") is not True or matches:
                raise ValueError("identity candidates changed; review again before writing")
        return matches
    except IdentityReview as error:
        if decision is None:
            raise
        if decision.get("incoming") != metadata:
            raise ValueError("identity decision is stale; review the current metadata")
        reuse = decision.get("reuse")
        if reuse and not decision.get("separate"):
            if reuse not in {x["key"] for x in error.review["candidates"]}:
                raise ValueError("identity decision must reuse a reported candidate key")
            return [client.get_item(reuse)]
        if decision.get("separate") is True and not reuse:
            return []
        raise ValueError("identity decision requires reuse=<candidate key> or separate=true")


def write_review_report(state_path, result):
    """Keep stdout thin; full evidence lives beside the existing checkpoint."""
    path = state_path.with_name("citation-identity-review.json")
    reviews = result.get("identity_reviews", {})
    path.write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if reviews:
        print(f"identity-review={len(reviews)} report={path}")
