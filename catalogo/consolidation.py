"""Quantitative views derived exclusively from confirmed export links."""
import pandas as pd


def consolidation_frames(frames):
    originals = frames['Registros originales']
    links = frames['Equivalencias confirmadas']
    if originals['ID registro'].duplicated().any():
        raise ValueError('Hay IDs de registro originales duplicados.')
    pairs = links[['ID registro', 'ID maestro']].drop_duplicates()
    if pairs['ID registro'].duplicated().any():
        raise ValueError('Un registro figura asociado a varios maestros.')
    source = originals.set_index('ID registro')
    for record_id, master_id in pairs.itertuples(index=False, name=None):
        if record_id not in source.index or source.at[record_id, 'ID maestro confirmado'] != master_id:
            raise ValueError('Un vínculo no coincide con el estado del registro original.')
    detail = links.drop_duplicates('ID registro').copy()
    detail = detail.merge(originals[['ID registro', 'Lote']], on='ID registro', how='left', validate='one_to_one')
    detail = detail[['ID maestro', 'Nombre maestro', 'Lote', 'ID registro', 'Fila', 'Nombre original',
                     'Referencia original', 'ID revisión', 'Procedencia']].sort_values(['ID maestro', 'Fila', 'ID registro'])
    columns = ['ID maestro', 'Nombre normalizado', 'Cantidad de registros asociados']
    if detail.empty:
        catalog = pd.DataFrame(columns=columns)
    else:
        if detail.groupby('ID maestro')['Nombre maestro'].nunique().gt(1).any():
            raise ValueError('Un maestro tiene nombres incompatibles en los vínculos.')
        catalog = (detail.groupby(['ID maestro', 'Nombre maestro'], as_index=False)['ID registro'].nunique()
                   .rename(columns={'Nombre maestro': 'Nombre normalizado', 'ID registro': 'Cantidad de registros asociados'}))
        catalog = catalog[columns].sort_values(['Cantidad de registros asociados', 'ID maestro'], ascending=[False, True])
    catalog = catalog.reset_index(drop=True)
    ranking = catalog.copy()
    ranking.insert(0, 'Posición', range(1, len(ranking) + 1))
    associated = set(detail['ID registro'])
    pending = set(frames['Pendientes de revisión']['ID registro'])
    all_ids = set(originals['ID registro'])
    if associated & pending or not (associated | pending) <= all_ids:
        raise ValueError('Los estados de asociación y revisión son inconsistentes.')
    other = all_ids - associated - pending
    similar = frames['Productos similares pero diferentes']
    similar_ids = set(similar['ID referencia'].dropna()) | set(similar['ID candidato'].dropna())
    if int(catalog['Cantidad de registros asociados'].sum()) != len(associated):
        raise ValueError('El catálogo consolidado no cuadra con su detalle.')
    summary = pd.DataFrame([
        ('Total de registros', len(all_ids), 'Filas originales del lote.'),
        ('Maestros con equivalencias confirmadas', len(catalog), 'Maestros presentes en el detalle de composición.'),
        ('Registros asociados', len(associated), 'IDs únicos con equivalencia confirmada, incluido el registro de referencia.'),
        ('Registros pendientes', len(pending), 'Sin asignación humana vigente.'),
        ('Confirmados sin equivalencia consolidada', len(other), 'Asignaciones humanas individuales fuera del detalle de equivalencias.'),
        ('Relaciones rechazadas', len(frames['Relaciones rechazadas']), 'Relaciones, no registros; no se suman al total.'),
        ('Productos similares separados', len(similar_ids), 'IDs distintos en relaciones similares vigentes; no se suman al total.'),
        ('Diferencia de control', len(all_ids) - len(associated) - len(pending) - len(other),
         'Total menos asociados, pendientes y confirmados sin equivalencia consolidada.'),
    ], columns=['Indicador', 'Cantidad', 'Interpretación'])
    return {'Catálogo consolidado': catalog, 'Detalle composición': detail.reset_index(drop=True),
            'Resumen limpieza': summary, 'Ranking productos': ranking}
