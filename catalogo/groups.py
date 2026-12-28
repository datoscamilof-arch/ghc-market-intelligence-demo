"""Disjoint proposals, checked directly against a representative."""
import hashlib
import json
from collections import defaultdict
from functools import lru_cache
from itertools import combinations

from rapidfuzz import fuzz, process

from .matcher import CRITICAL, IDENTITY, assess, safe_references
from .standardizer import attributes, normalize, plain


def as_product(record):
    attrs = {**json.loads(record["attributes"]), **attributes(record["original"])}
    mapping = {"Material": "material", "Dimensiones": "dimensions", "Esterilidad": "sterility",
               "Calibre": "gauge", "Presentación": "packaging", "Marca": "brand",
               "Referencia": "reference", "Capacidad": "capacity"}
    return {"id": record["id"], "name": record["original"],
            **{field: attrs[label] for label, field in mapping.items() if label in attrs}}


def pair_checker(records, dictionary, safe):
    by_id = {r["id"]: r for r in records}
    signatures = {i: (r["original"], r["attributes"]) for i, r in by_id.items()}
    representative = {}
    for i, signature in signatures.items():
        representative.setdefault(signature, i)

    @lru_cache(maxsize=None)
    def check(a, b):
        left, right = by_id[representative[a]], by_id[representative[b]]
        return assess(left["original"], as_product(right), dictionary, json.loads(left["attributes"]),
                      safe_refs=safe)

    def compare_ids(a, b):
        return check(signatures[a], signatures[b])
    return compare_ids


class CandidateIndex:
    def __init__(self, records, dictionary=()):
        self.safe = safe_references(records, dictionary)
        self.keys = {r["id"]: normalize(r["original"], dictionary) for r in records}
        self.attrs = {r["id"]: {**attributes(self.keys[r["id"]]),
                                **{k: v for k, v in json.loads(r["attributes"]).items() if k == "Referencia" and v}}
                      for r in records}
        self.exact, self.types, self.refs = defaultdict(list), defaultdict(set), defaultdict(list)
        self.signatures = defaultdict(list)
        for i, key in self.keys.items():
            self.exact[key].append(i)
            self.types[self.attrs[i].get("Tipo", "")].add(key)
            ref = plain(self.attrs[i].get("Referencia", "")).strip()
            if ref in self.safe:
                self.refs[ref].append(i)
            signature = self.signature(i)
            if signature:
                self.signatures[signature].append(i)

    def signature(self, ident):
        attrs = self.attrs[ident]
        if not attrs.get("Tipo") or not ((attrs.keys() & CRITICAL) - {"Referencia"}):
            return None
        return tuple(sorted((k, plain(v).strip()) for k, v in attrs.items() if k not in IDENTITY or k == "Tipo"))

    def lookup(self, ident):
        key = self.keys[ident]
        typ = self.attrs[ident].get("Tipo", "")
        ref = plain(self.attrs[ident].get("Referencia", "")).strip()
        candidates = set(self.exact[key]) if key else set()
        if ref in self.safe:
            candidates.update(self.refs[ref])
        signature = self.signature(ident)
        if signature:
            candidates.update(self.signatures[signature])
        if typ:
            for name, _, _ in process.extract(key, sorted(self.types[typ]), scorer=fuzz.ratio,
                                               limit=60, score_cutoff=65):
                candidates.update(self.exact[name])
        candidates.discard(ident)
        return candidates


def build_groups(records, dictionary=(), rejected_pairs=()):
    pending = {r["id"]: r for r in records if r.get("decision") in (None, "Pendiente")}
    index = CandidateIndex(records, dictionary)
    safe = index.safe
    rejected = {frozenset(pair) for pair in rejected_pairs}
    keys, attrs = index.keys, index.attrs
    compare_ids = pair_checker(records, dictionary, safe)
    remaining = set(pending)
    order = sorted(pending, key=lambda i: (-len(keys[i]), i))
    groups = []
    for anchor_id in order:
        if anchor_id not in remaining:
            continue
        remaining.remove(anchor_id)
        anchor = pending[anchor_id]
        key = keys[anchor_id]
        typ = attrs[anchor_id].get("Tipo", "")
        candidates = index.lookup(anchor_id)
        members, excluded = [], []
        accepted = [anchor_id]
        for ident in sorted(candidates & remaining):
            if frozenset((key, keys[ident])) in rejected:
                continue
            record = pending[ident]
            result = compare_ids(ident, anchor_id)
            member = {"record": record, "assessment": result}
            coherent = result["reviewable"] and all(
                frozenset((keys[ident], keys[other])) not in rejected and compare_ids(ident, other)["reviewable"]
                for other in accepted
            )
            if coherent:
                members.append(member)
                accepted.append(ident)
            elif len(excluded) < 8:
                if result["reviewable"]:
                    member["assessment"] = {**result, "reviewable": False,
                                            "reason": "Conflicto con otro candidato del grupo."}
                excluded.append(member)
        # Only direct, reviewable candidates are reserved. Exclusions are informational.
        remaining.difference_update(m["record"]["id"] for m in members)
        group_id = hashlib.sha256(f"{anchor['batch_id']}:{anchor_id}".encode()).hexdigest()[:10].upper()
        groups.append({"id": group_id, "anchor": anchor, "type": typ,
                       "family": attrs[anchor_id].get("Familia", ""), "members": members, "excluded": excluded,
                       "direct_pairs": len(accepted) * (len(accepted) - 1) // 2})
    return sorted(groups, key=lambda g: (-len(g["members"]), g["anchor"]["id"]))
