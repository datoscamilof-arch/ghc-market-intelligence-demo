import csv
import io


def demo_csv():
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Etiqueta", "Familia", "Nombre producto"])
    families = ["GASA", "APÓSITO", "CATÉTER", "SONDA", "EQUIPO DE INFUSIÓN", "CÁNULA",
                "MASCARILLA", "BOLSA DE DRENAJE", "ELEMENTO DE FIJACIÓN"]
    for family in families:
        for size in (5, 10, 15, 20, 25):
            spelling = "ESTREIL" if size == 15 else "ESTERIL"
            for name in (f"{family} ESTÉRIL {size}X10 CM", f"{family} {spelling} {size} * 10 CM",
                         f"{family} NO ESTERIL {size} X 10 CM CAJA X 20", f"{family} ESTÉRIL {size}X10 CM"):
                writer.writerow(["DEMO FICTICIA", family, name])
    return output.getvalue().encode("utf-8-sig")
