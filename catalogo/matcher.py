import re
from collections import Counter

from rapidfuzz import fuzz

from .standardizer import attributes, normalize, plain

FIELDS = {"Material": "material", "Dimensiones": "dimensions", "Esterilidad": "sterility",
          "Calibre": "gauge", "Presentación": "packaging", "Marca": "brand", "Referencia": "reference",
          "Capacidad": "capacity"}
IDENTITY = {"Tipo", "Familia", "Subfamilia"}
CRITICAL = {"Material", "Dimensiones", "Esterilidad", "Calibre", "Presentación", "Referencia",
            "Capacidad", "Población", "Flujo", "Válvula", "Reservorio", "Modalidad", "Función", "Látex",
            "Tratamiento", "Caudal", "Presión", "Longitud"}


def without_reference(text):
    text = re.sub(r"^\s*\d{2,}-\d{2,}\s+(?=[A-Z])", "", text)
    return re.sub(r"\b(?:REFERENCIA|REF|SKU)\b(?:\s+|[:.-]\s*)[A-Z0-9./-]+", "", text)


def description_tokens(name, dictionary):
    text = without_reference(normalize(name, dictionary))
    synonyms = {"MASCARA": "MASCARILLA", "MASCARAS": "MASCARILLA", "MASCARILLAS": "MASCARILLA",
                "CANULAS": "CANULA", "GASAS": "GASA", "CATETERES": "CATETER", "SONDAS": "SONDA",
                "CENTIMETROS": "CM", "MILIMETROS": "MM"}
    return Counter(synonyms.get(token, token) for token in re.findall(r"[A-Z0-9]+", text)
                   if token not in {"DE", "DEL", "PARA"})


def different(label, a, b):
    a, b = plain(a).strip(), plain(b).strip()
    if label == "Dimensiones":
        a = attributes(a).get("Dimensiones", a)
        b = attributes(b).get("Dimensiones", b)
        # Missing units are uncertainty, never proof of equality.
    return a != b


def compare(original, candidate, dictionary=(), candidate_attributes=None):
    left = attributes(normalize(original, dictionary))
    right = attributes(normalize(candidate, dictionary))
    if candidate_attributes:
        right.update({k: str(v).upper() for k, v in candidate_attributes.items() if v})
    differences = {k: (left[k], right[k]) for k in left.keys() & right.keys() if different(k, left[k], right[k])}
    score = round(fuzz.ratio(normalize(original, dictionary), normalize(candidate, dictionary)), 1)
    return score, left, right, differences


def classify(score, differences, high=90, medium=75, low=55):
    if differences or score < low:
        return "Sin coincidencia suficiente"
    if score >= high:
        return "Similitud alta"
    if score >= medium:
        return "Similitud media"
    return "Similitud baja"


def assess(original, product, dictionary=(), source_attributes=None, thresholds=(90, 75, 55), safe_refs=(),
           confirmed_alias=False):
    """Evaluate the canonical master, never an alias, for technical compatibility."""
    score, left, right, differences = compare(original, product["name"], dictionary)
    # Imported attributes may contain old taxonomy values. Recompute identity from the name.
    left.update({k: v for k, v in (source_attributes or {}).items() if k not in IDENTITY and v})
    for label, field in FIELDS.items():
        if product.get(field):
            right[label] = str(product[field]).upper()
    for label in left.keys() & right.keys():
        if different(label, left[label], right[label]):
            differences[label] = (left[label], right[label])
    a, b = description_tokens(original, dictionary), description_tokens(product["name"], dictionary)
    if a != b:
        differences["Descripción sin validar"] = (" ".join((a - b).elements()), " ".join((b - a).elements()))
    def numbers(name):
        text = without_reference(normalize(name, dictionary))
        return Counter(re.findall(r"\d+(?:[.,]\d+)?", text))
    if numbers(original) != numbers(product["name"]):
        differences["Valores numéricos"] = (str(dict(numbers(original))), str(dict(numbers(product["name"]))))
    missing = {label: (left.get(label, "No informado"), right.get(label, "No informado"))
               for label in CRITICAL if bool(left.get(label)) != bool(right.get(label))}
    reasons = []
    if not left.get("Tipo") or not right.get("Tipo"):
        reasons.append("Tipo de dispositivo sin identificar en uno o ambos registros")
    if "Tipo" in differences:
        reasons.append("Tipos de dispositivo incompatibles")
    if differences:
        reasons.append("Existen diferencias técnicas o funcionales")
    if missing:
        reasons.append("Faltan atributos críticos para confirmar equivalencia")
    reference = bool(left.get("Referencia") and right.get("Referencia") and
                     not different("Referencia", left["Referencia"], right["Referencia"]))
    reference_verified = bool(reference and plain(left["Referencia"]).strip() in safe_refs)
    exact = bool(normalize(original, dictionary) and normalize(original, dictionary) == normalize(product["name"], dictionary))
    shared = (left.keys() & right.keys() & CRITICAL) - {"Referencia"}
    if not shared and not reference_verified and not exact:
        reasons.append("No hay evidencia técnica adicional al nombre del dispositivo")
    # An exact, nonempty description can be reviewed even without a taxonomy match.
    if exact and not differences and not missing:
        reasons = []
    eligible = not reasons
    technical_differences = set(differences) - {"Descripción sin validar"}
    confirmed_compatible = bool(confirmed_alias and not technical_differences and not missing and
                                left.get("Tipo") == right.get("Tipo"))
    reviewable = bool(not technical_differences and not missing and
                      (exact or confirmed_compatible or (left.get("Tipo") and left.get("Tipo") == right.get("Tipo") and
                                 (shared or reference_verified))))
    explanation = ("Equivalencia humana vigente sin contradicciones" if confirmed_compatible else
                   "Nombre normalizado idéntico" if exact and eligible else
                   "Referencia y contexto compatibles; revisar redacción" if reference_verified and reviewable and not eligible else
                   "Referencia y contexto compatibles" if reference_verified and eligible else
                   "; ".join(reasons) if reasons else "Tipo y atributos técnicos compatibles")
    return dict(product_id=product.get("id"), name=product["name"], score=score, attributes=left,
                candidate_attributes=right, differences=differences, missing=missing, reference=reference,
                reference_verified=reference_verified, exact=exact,
                eligible=eligible, reviewable=reviewable, confirmed_alias=confirmed_compatible, reason=explanation,
                level=classify(score, {**differences, **missing, **({"Tipo": True} if not eligible else {})}, *thresholds))


def safe_references(records, dictionary=()):
    """References are strong only within a context without conflicting known attributes."""
    from collections import defaultdict
    import json
    contexts = defaultdict(list)
    for record in records:
        attrs = attributes(normalize(record.get("original", record.get("name", "")), dictionary))
        stored = record.get("attributes", {})
        if isinstance(stored, str):
            stored = json.loads(stored)
        attrs.update({k: v for k, v in stored.items() if k not in IDENTITY and v})
        for label, field in FIELDS.items():
            if record.get(field):
                attrs[label] = record[field]
        ref = plain(attrs.get("Referencia", "")).strip()
        if ref:
            contexts[ref].append(attrs)
    safe = set()
    for ref, items in contexts.items():
        types = {a.get("Tipo") for a in items}
        if None in types or len(types) != 1:
            continue
        if all(len({plain(a[label]).strip() for a in items if a.get(label)}) <= 1
               for label in CRITICAL - {"Referencia"} | {"Marca"}):
            safe.add(ref)
    return safe


def candidates(original, products, dictionary=(), aliases=(), thresholds=(90, 75, 55), source_attributes=None, safe_refs=()):
    original_key = normalize(original, dictionary)
    equivalents = set()
    for entry in dictionary:
        if entry["kind"] == "Comercial":
            a, b = normalize(entry["source"], dictionary), normalize(entry["target"], dictionary)
            if original_key == a:
                equivalents.add(b)
            elif original_key == b:
                equivalents.add(a)
    results = []
    for product in products:
        item = assess(original, product, dictionary, source_attributes, thresholds, safe_refs)
        names = [product["name"]] + [a["name"] for a in aliases if a["product_id"] == product["id"]]
        item["commercial"] = any(normalize(name, dictionary) in equivalents for name in names)
        item["alias_match"] = any(normalize(name, dictionary) == original_key for name in names[1:])
        results.append(item)
    return sorted(results, key=lambda r: (r["eligible"], r["reference"], r["commercial"], r["alias_match"], r["score"]),
                  reverse=True)
