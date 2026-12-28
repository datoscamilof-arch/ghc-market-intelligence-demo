import re
import unicodedata

from .devices import functional, identify


def plain(value):
    return "".join(c for c in unicodedata.normalize("NFKD", str(value).upper())
                   if not unicodedata.combining(c))


def normalize(value, dictionary=()):
    text = plain(value).replace("×", "X").replace("*", "X")
    protected = {}
    def protect_reference(match):
        marker = chr(0xE000 + len(protected))
        protected[marker] = match[2]
        return match[1] + marker
    text = re.sub(r"(\b(?:REFERENCIA|REF|SKU)\b[.\s:]+)([A-Z0-9]+(?:[-./][A-Z0-9]+)*)",
                  protect_reference, text)
    text = re.sub(r"\b(?:[A-Z]\.){2,}[A-Z]?\.?", lambda m: m[0].replace(".", ""), text)
    text = re.sub(r"[–—]", " ", text)
    def word_separator(match):
        before = text[:match.start()]
        return match[0] if re.search(r"\b(?:REF|REFERENCIA|SKU)[.\s:]*$", before) or not before.strip() else match[0].replace("-", " ")
    text = re.sub(r"(?<![A-Z0-9-])[A-Z]+-[A-Z]+(?![A-Z0-9-])", word_separator, text)
    text = re.sub(r"(?<!\d)[.,]|[.,](?!\d)", " ", text)
    text = re.sub(r"\s+-\s+|\s+-$|^-\s+", " ", text)
    text = re.sub(r"[()\[\]{}]", " ", text)
    text = re.sub(r"\bPAQ\b", "PAQUETE", text)
    text = re.sub(r"(?<=\d)\s*X\s*(?=\d)", "X", text)
    text = re.sub(r"[^A-Z0-9.,/\-\s\ue000-\uf8ff]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    for entry in dictionary:
        if entry["kind"] == "Lingüística":
            source, target = plain(entry["source"]), plain(entry["target"])
            text = re.sub(r"(?<!\w)" + re.escape(source) + r"(?!\w)", lambda _: target, text)
    for marker, reference in protected.items():
        text = text.replace(marker, reference)
    return re.sub(r"\s+", " ", text).strip()


TYPES = {
    "GASA": "GASA", "GASAS": "GASA", "APOSITO": "APÓSITO", "APOSITOS": "APÓSITO",
    "CATETER": "CATÉTER", "CATETERES": "CATÉTER", "SONDA": "SONDA", "SONDAS": "SONDA",
    "CANULA": "CÁNULA", "CANULAS": "CÁNULA", "MASCARILLA": "MASCARILLA",
    "MASCARILLAS": "MASCARILLA", "BOLSA": "BOLSA", "BOLSAS": "BOLSA",
    "FIJACION": "FIJACIÓN", "INFUSION": "INFUSIÓN",
}


def attributes(value):
    text = plain(value)
    out = {**identify(text), **functional(text)}
    capacity = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(ML|CC|L|LITROS?)\b(?!\s*/)", text)
    if capacity:
        from decimal import Decimal
        amount = Decimal(capacity[1].replace(",", "."))
        if capacity[2] in ("L", "LITRO", "LITROS"):
            amount *= 1000
        out["Capacidad"] = f"{amount.normalize():f} ML"
    for label, pattern in {
        "Caudal": r"\b(\d+(?:[.,]\d+)?)\s*(L|ML)\s*/\s*MIN\b",
        "Presión": r"\b(\d+(?:[.,]\d+)?)\s*(PSI|MMHG|KPA)\b",
        "Longitud": r"\b(\d+(?:[.,]\d+)?)\s*(PULGADAS?|YDS|CM|MM|M)\b",
    }.items():
        match = re.search(pattern, text)
        if match and (label != "Longitud" or "Dimensiones" not in out):
            out[label] = " ".join(match.groups())
    dim = re.search(r"\b(\d+(?:[.,]\d+)?(?:\s*[X*×]\s*\d+(?:[.,]\d+)?){1,2})\s*(CENTIMETROS|MILIMETROS|METROS|CM|MM|M)?\b", text)
    if dim:
        out.pop("Longitud", None)
        unit = {"CENTIMETROS": "CM", "MILIMETROS": "MM", "METROS": "M"}.get(dim[2], dim[2])
        out["Dimensiones"] = re.sub(r"\s+", "", dim[1]).replace("*", "X").replace("×", "X") + (f" {unit}" if unit else "")
    if re.search(r"\b(?:NO\s+ESTERIL|NO\s+ESTERILES|NON[- ]STERILE)\b", text):
        out["Esterilidad"] = "NO ESTÉRIL"
    elif re.search(r"\bESTERIL(?:ES)?\b", text):
        out["Esterilidad"] = "ESTÉRIL"
    for material in ("ALGODON", "LATEX", "SILICONA", "PVC", "POLIURETANO", "NITRILO", "ACERO"):
        if re.search(r"\b" + material + r"\b", text) and not re.search(
                r"\b(?:LIBRE DE|SIN|NO CONTIENE)\s+" + material + r"\b", text):
            out["Material"] = material
            break
    for field, pattern in {
        "Calibre": r"\b(\d+(?:[.,]\d+)?)\s*(G|FR|GAUGE)\b",
        "Presentación": r"\b(CAJA|PAQUETE|PAQ|BOLSA|ROLLO|UNIDAD)\s*(?:X\s*)?(\d+)\b",
        "Marca": r"\bMARCA\s*[:\-]?\s*([A-Z0-9-]+)",
        "Referencia": r"\b(?:REFERENCIA|REF|SKU)\b[.\s:\-]*([A-Z0-9-]+)",
    }.items():
        match = re.search(pattern, text)
        if match:
            out[field] = " ".join(match.groups())
    if "Referencia" not in out and out.get("Tipo"):
        leading_code = re.match(r"^\s*(\d{2,}-\d{2,})\s+[A-Z]", text)
        if leading_code:
            out["Referencia"] = leading_code[1]
    if "Presentación" in out:
        out["Presentación"] = out["Presentación"].replace("PAQ ", "PAQUETE ")
    if "Calibre" not in out:
        size = re.search(r"\bN(?:RO|UMERO|[º°.]?)\s*(\d+)\b", text)
        if size:
            out["Calibre"] = "N" + size[1]
    return out
