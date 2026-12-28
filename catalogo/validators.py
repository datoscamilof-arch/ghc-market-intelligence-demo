import csv
import io
import json
import zipfile
from pathlib import Path

import pandas as pd

from .standardizer import attributes, normalize

MAX_BYTES = 20 * 1024 * 1024


def load_file(name, content):
    ext = Path(name).suffix.lower()
    if ext not in {".xlsx", ".xls", ".csv"}:
        raise ValueError("Formato permitido XLSX, XLS o CSV.")
    if not content or len(content) > MAX_BYTES:
        raise ValueError("El archivo debe tener contenido y pesar como máximo 20 MB.")
    try:
        if ext == ".xlsx":
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if sum(e.file_size for e in entries) > 150 * 1024 * 1024:
                    raise ValueError("Libro descomprimido demasiado grande.")
                if any("vbaproject" in e.filename.lower() for e in entries):
                    raise ValueError("No se admiten libros con macros.")
            sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, dtype=str, keep_default_na=False, engine="openpyxl")
        elif ext == ".xls":
            sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, dtype=str, keep_default_na=False, engine="xlrd")
        else:
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = content.decode("cp1252")
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t").delimiter
            except csv.Error:
                delimiter = ","
            sheets = {"CSV": pd.read_csv(io.StringIO(text), sep=delimiter, dtype=str, keep_default_na=False)}
        if not sheets or any(len(f.columns) == 0 for f in sheets.values()):
            raise ValueError("No se encontraron columnas.")
        return sheets
    except Exception as exc:
        raise ValueError(f"No se pudo leer el archivo: {exc}") from exc


def guess_column(frame):
    for col in frame.columns:
        if any(word in normalize(col) for word in ("PRODUCTO", "DESCRIPCION", "NOMBRE", "INSUMO")):
            return col
    return frame.columns[0]


def inspect_rows(frame, column, dictionary=()):
    repeated = frame.duplicated(keep=False)
    rows = []
    for pos, (_, row) in enumerate(frame.iterrows()):
        payload = {str(k): str(v) for k, v in row.items()}
        original = str(row[column])
        normalized = normalize(original, dictionary)
        issues = []
        if any(not v.strip() for v in payload.values()):
            issues.append("Celdas vacías")
        if repeated.iloc[pos]:
            issues.append("Fila repetida")
        if original != original.strip() or "  " in original or any(ord(c) < 32 for c in original):
            issues.append("Espaciado o caracteres de control")
        if not normalized:
            issues.append("Nombre vacío")
        rows.append(dict(row_number=pos + 2, original=original, payload=json.dumps(payload, ensure_ascii=False),
                         normalized=normalized, attributes=json.dumps(attributes(normalized), ensure_ascii=False),
                         issues=json.dumps(issues, ensure_ascii=False)))
    return rows
