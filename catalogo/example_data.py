"""Catálogo de ejemplo conservado sin cambios de contenido."""
from base64 import b64decode
from io import BytesIO
from pathlib import Path

import pandas as pd

EXAMPLE_NAME = 'GHC_datos_prueba_productos_1500_registros.xlsx'


def example_bytes():
    encoded = Path(__file__).with_name('ejemplo_1500.b64').read_text(encoding='ascii')
    return b64decode(encoded)


def import_example(db, content):
    frame = pd.read_excel(BytesIO(content), sheet_name='Registros_para_importar',
                          dtype=str, keep_default_na=False,
                          usecols=lambda name: str(name).strip().casefold() != 'clave_control_no_importar')
    if len(frame) != 1500 or 'Nombre_producto_original' not in frame:
        raise ValueError('El ejemplo debe tener 1.500 filas y la columna Nombre_producto_original.')
    return db.import_batch(EXAMPLE_NAME, 'Registros_para_importar', 'Nombre_producto_original',
                           frame, content, reference_column=None)
