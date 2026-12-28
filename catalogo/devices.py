"""Conservative device taxonomy. Only explicit names establish device identity."""
import re
from functools import lru_cache

# Specific patterns precede general ones at the same position.
_RULES = [
    (r"INHALOCAMARAS?|CAMARAS? ESPACIADORAS?|CAMARAS? DE INHALACION", "INHALOCÁMARA", "Terapia respiratoria", "Cámaras espaciadoras"),
    (r"CANULAS? NASALES?", "CÁNULA NASAL", "Oxigenoterapia", "Cánulas nasales"),
    (r"CANULAS? TRAQUEALES?", "CÁNULA TRAQUEAL", "Vía aérea", "Cánulas traqueales"),
    (r"MASCARAS?|MASCARILLAS?", "MASCARILLA", "Protección y terapia respiratoria", "Mascarillas"),
    (r"NEBULIZADORES?", "NEBULIZADOR", "Terapia respiratoria", "Nebulización"),
    (r"CANULAS?", "CÁNULA", "Vía aérea", "Cánulas"),
    (r"GASAS?", "GASA", "Curación", "Gasas"),
    (r"APOSITOS?", "APÓSITO", "Curación", "Apósitos"),
    (r"CATETERES|CATETER", "CATÉTER", "Acceso y drenaje", "Catéteres"),
    (r"SONDAS?", "SONDA", "Acceso y drenaje", "Sondas"),
    (r"EQUIPOS? DE INFUSION", "EQUIPO DE INFUSIÓN", "Infusión", "Equipos de infusión"),
    (r"EQUIPOS? (?:DE )?EXTENSION (?:PARA )?VENOCLISIS", "EXTENSIÓN DE VENÓCLISIS", "Infusión", "Extensiones"),
    (r"EQUIPOS? MICROGOTEROS?|MICROGOTEROS?", "MICROGOTERO", "Infusión", "Microgoteros"),
    (r"MACROGOTEROS?", "MACROGOTERO", "Infusión", "Macrogoteros"),
    (r"BURETAS?|BURETROL", "BURETA", "Infusión", "Buretas"),
    (r"CIRCUITOS? (?:DE )?ANESTESIA|ANESTHESIA CIRCUITS?", "CIRCUITO DE ANESTESIA", "Anestesia", "Circuitos"),
    (r"TUBOS? ENDOTRAQUEALES?", "TUBO ENDOTRAQUEAL", "Vía aérea", "Tubos endotraqueales"),
    (r"HUMIDIFICADORES?", "HUMIDIFICADOR", "Terapia respiratoria", "Humidificadores"),
    (r"KITS? VENTURI", "KIT VENTURI", "Oxigenoterapia", "Kits Venturi"),
    (r"BOLSAS? URINARIAS?", "BOLSA URINARIA", "Drenaje", "Bolsas urinarias"),
    (r"CONTENEDOR(?:ES)? (?:DE )?ASPIRACION|LINER", "CONTENEDOR DE ASPIRACIÓN", "Aspiración", "Contenedores"),
    (r"FIJADOR(?:ES)? BANDA (?:PARA )?PIERNA", "FIJADOR DE PIERNA", "Fijación", "Fijadores"),
    (r"BOLSAS? DE DRENAJE", "BOLSA DE DRENAJE", "Drenaje", "Bolsas de drenaje"),
    (r"JERINGAS?", "JERINGA", "Administración", "Jeringas"),
    (r"AGUJAS?", "AGUJA", "Administración", "Agujas"),
    (r"GUANTES?", "GUANTE", "Protección", "Guantes"),
    (r"APOSITOS? ADHESIVOS?", "APÓSITO", "Curación", "Apósitos"),
    (r"ELEMENTOS? DE FIJACION|CINTAS? ADHESIVAS?", "FIJACIÓN", "Fijación", "Elementos de fijación"),
]
RULES = [(re.compile(r"\b(?:" + p + r")\b"), typ, family, subfamily)
         for p, typ, family, subfamily in _RULES]


@lru_cache(maxsize=8192)
def identify(text):
    found = []
    for priority, (pattern, typ, family, subfamily) in enumerate(RULES):
        match = pattern.search(text)
        if match:
            found.append((match.start(), priority, typ, family, subfamily))
    if not found:
        return {}
    _, _, typ, family, subfamily = min(found)
    if typ == "MASCARILLA":
        for phrase, subtype in (("NO REINHALACION", "No reinhalación"), ("VENTURI", "Venturi"),
                                ("ANESTESIA", "Anestesia"), ("NEBULIZACION", "Nebulización")):
            if phrase in text:
                subfamily = subtype
                break
    return {"Tipo": typ, "Familia": family, "Subfamilia": subfamily}


def functional(text):
    result = {}
    rules = {
        "Población": [(r"NEONATAL(?:ES)?|RECIEN NACIDO", "NEONATAL"),
                      (r"PEDIATRIC[OA]S?", "PEDIÁTRICA"), (r"ADULT[OA]S?", "ADULTO")],
        "Flujo": [(r"BAJO FLUJO", "BAJO"), (r"ALTO FLUJO", "ALTO")],
        "Válvula": [(r"SIN VALVULA", "SIN VÁLVULA"), (r"CON VALVULA", "CON VÁLVULA")],
        "Reservorio": [(r"SIN RESERVORIO|SIN RESERVA", "SIN RESERVORIO"),
                       (r"CON RESERVORIO|CON RESERVA", "CON RESERVORIO")],
        "Modalidad": [(r"NO REINHALACION|NO REINHALANTE", "NO REINHALACIÓN"),
                      (r"REINHALACION PARCIAL", "REINHALACIÓN PARCIAL"),
                      (r"VENTURI", "VENTURI"), (r"NEBULIZACION|NEBULIZADORA", "NEBULIZACIÓN"),
                      (r"OXIGENO|OXIGENOTERAPIA", "OXIGENOTERAPIA")],
        "Función": [(r"SUCCION|ASPIRACION", "SUCCIÓN"), (r"FOLEY", "FOLEY"),
                    (r"ANESTESIA", "ANESTESIA"), (r"VESO?CALISIS|VENE?OCLISIS", "VENÓCLISIS")],
        "Látex": [(r"LIBRE DE LATEX|SIN LATEX", "SIN LÁTEX"), (r"CON LATEX", "CON LÁTEX")],
        "Tratamiento": [(r"HIDROFILA|HIDROFILO", "HIDRÓFILO"),
                        (r"VASELINADA|VASELINADO", "VASELINADO"), (r"IMPREGNADA|IMPREGNADO", "IMPREGNADO")],
    }
    for label, patterns in rules.items():
        for pattern, value in patterns:
            if re.search(r"\b(?:" + pattern + r")\b", text):
                result[label] = value
                break
    return result
