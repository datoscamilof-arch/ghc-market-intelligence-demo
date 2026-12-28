"""A single read-only catalog snapshot for preview and Excel export."""
from collections import Counter, OrderedDict
from io import BytesIO
import json

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .standardizer import attributes, plain
from .consolidation import consolidation_frames

SHEETS = OrderedDict([
    ('Resumen', 'Resumen'),
    ('Catálogo normalizado', 'Catálogo normalizado'),
    ('Registros originales', 'Registros originales'),
    ('Equivalencias confirmadas', 'Equivalencias confirmadas'),
    ('Productos similares pero diferentes', 'Similares diferentes'),
    ('Relaciones rechazadas', 'Relaciones rechazadas'),
    ('Pendientes de revisión', 'Pendientes de revisión'),
    ('Historial de decisiones', 'Historial de decisiones'),
    ('Catálogo consolidado', 'Catálogo consolidado'),
    ('Detalle composición', 'Detalle composición'),
    ('Resumen limpieza', 'Resumen limpieza'),
    ('Ranking productos', 'Ranking productos'),
])

CAT_COLUMNS = ['ID maestro', 'Nombre catálogo', 'Estado', 'ID registro sin asignar',
               'Nombre original sin asignar', 'Referencia original sin asignar', 'Registros vinculados',
               'Referencia maestra', 'Material', 'Dimensiones', 'Esterilidad', 'Calibre', 'Capacidad', 'Presentación']
ORIGINAL_COLUMNS = ['ID registro', 'Lote', 'Fila', 'Nombre original', 'Referencia original',
                    'Columna seleccionada como referencia', 'Valor columna seleccionada', 'ID maestro confirmado', 'Estado']
LINK_COLUMNS = ['ID registro', 'Fila', 'Nombre original', 'Referencia original', 'ID maestro',
                'Nombre maestro', 'ID revisión', 'Procedencia']
PAIR_COLUMNS = ['ID decisión', 'ID referencia', 'Nombre referencia', 'SKU referencia', 'ID candidato',
                'Nombre candidato', 'SKU candidato', 'Fecha']
HISTORY_COLUMNS = ['Tipo', 'ID decisión', 'ID registro', 'Nombre original', 'ID maestro', 'Decisión',
                   'Procedencia', 'ID revisión de origen', 'Fecha', 'Estado']


def ambiguous_column(column):
    name = plain(column or '')
    return 'REFERENCIAL' in name and any(word in name for word in ('CATEGORIA', 'FAMILIA'))


def frame(rows, columns):
    return pd.DataFrame(rows, columns=columns)


def catalog_frames(db, batch):
    """Read one consistent batch snapshot. Never infer links from names or aliases."""
    with db.connection() as conn:
        conn.execute('BEGIN')

        def query(sql, params=()):
            return [dict(r) for r in conn.execute(sql, params)]

        batch_info = query('SELECT reference_column FROM batches WHERE id=?', (batch,))
        if not batch_info:
            raise ValueError('El lote solicitado no existe.')
        column = batch_info[0]['reference_column']
        records = query('SELECT * FROM records WHERE batch_id=? ORDER BY row_number,id', (batch,))
        by_id = {r['id']: r for r in records}
        products = {p['id']: p for p in query('SELECT * FROM products')}
        reviews = query("SELECT v.*,d.source_review_id, (SELECT e.origin FROM alias_evidence e "
                        "WHERE e.review_id=v.id ORDER BY e.id DESC LIMIT 1) AS origin "
                        "FROM reviews v JOIN records r ON r.id=v.record_id "
                        "LEFT JOIN review_dependencies d ON d.derived_review_id=v.id WHERE r.batch_id=? ORDER BY v.id", (batch,))
        latest = {v['record_id']: v for v in reviews}
        actions = query('SELECT a.*,u.created AS undone FROM group_actions a JOIN records r ON r.id=a.anchor_id '
                        'LEFT JOIN group_undos u ON u.action_id=a.id WHERE r.batch_id=? ORDER BY a.id', (batch,))
        members = query('SELECT m.* FROM group_members m JOIN group_actions a ON a.id=m.action_id '
                        'JOIN records r ON r.id=a.anchor_id WHERE r.batch_id=? ORDER BY m.record_id', (batch,))

    action_for_review = {}
    for action in actions:
        for review in json.loads(action['details']).get('reviews', []):
            action_for_review[review] = action
    confirmed = {}
    for record_id, review in latest.items():
        product = products.get(review['product_id'])
        action = action_for_review.get(review['id'])
        if (review['origin'] == 'Usuario' and review['decision'] in ('Aceptada', 'Nuevo')
                and product and product['status'] != 'Archivado'
                and (action is None or (action['kind'] in ('Iguales', 'Similares') and not action['undone']))):
            confirmed[record_id] = review

    def original_ref(record):
        payload = json.loads(record['payload'])
        selected = payload.get(column, '') if column else ''
        if column and not ambiguous_column(column):
            return selected
        return attributes(record['original']).get('Referencia', '')

    originals, links, pending = [], [], []
    for r in records:
        review = confirmed.get(r['id'])
        payload = json.loads(r['payload'])
        status = 'Confirmado por persona' if review else 'Pendiente de confirmación'
        item = {'ID registro': r['id'], 'Lote': batch, 'Fila': r['row_number'], 'Nombre original': r['original'],
                'Referencia original': original_ref(r), 'Columna seleccionada como referencia': column or '',
                'Valor columna seleccionada': payload.get(column, '') if column else '',
                'ID maestro confirmado': review['product_id'] if review else None, 'Estado': status}
        originals.append({**item, **{'Origen · ' + k: v for k, v in payload.items()
                                    if str(k).strip().casefold() != 'clave_control_no_importar'}})
        if review:
            links.append({'ID registro': r['id'], 'Fila': r['row_number'], 'Nombre original': r['original'],
                          'Referencia original': original_ref(r), 'ID maestro': review['product_id'],
                          'Nombre maestro': products[review['product_id']]['name'], 'ID revisión': review['id'],
                          'Procedencia': 'Confirmación humana'})
        else:
            pending.append({k: item[k] for k in ('ID registro', 'Fila', 'Nombre original', 'Referencia original', 'Estado')})

    counts = Counter(v['product_id'] for v in confirmed.values())
    links = [link for link in links
             if (action_for_review.get(confirmed[link['ID registro']]['id'], {}).get('kind') != 'Similares')
             and (confirmed[link['ID registro']]['decision'] == 'Aceptada' or counts[link['ID maestro']] > 1)]
    catalog = []
    fields = {'Referencia maestra': 'reference', 'Material': 'material', 'Dimensiones': 'dimensions',
              'Esterilidad': 'sterility', 'Calibre': 'gauge', 'Capacidad': 'capacity', 'Presentación': 'packaging'}
    for product_id, count in sorted(counts.items()):
        product = products[product_id]
        catalog.append({'ID maestro': product_id, 'Nombre catálogo': product['name'], 'Estado': 'Confirmado por persona',
                        'Registros vinculados': count,
                        **{label: product.get(key) or '' for label, key in fields.items()}})
    for r in records:
        if r['id'] not in confirmed:
            catalog.append({'Nombre catálogo': r['normalized'] or r['original'], 'Estado': 'Pendiente de confirmación',
                            'ID registro sin asignar': r['id'], 'Nombre original sin asignar': r['original'],
                            'Referencia original sin asignar': original_ref(r), 'Registros vinculados': 0})

    by_action = {}
    for member in members:
        by_action.setdefault(member['action_id'], []).append(member['record_id'])
    similar, rejected, history = [], [], []
    for action in actions:
        anchor = by_id.get(action['anchor_id'])
        if not anchor:
            continue
        history.append({'Tipo': 'Grupo', 'ID decisión': action['id'], 'ID registro': anchor['id'],
                        'Nombre original': anchor['original'], 'Decisión': action['kind'], 'Procedencia': 'Usuario',
                        'Fecha': action['created'], 'Estado': 'Deshecha' if action['undone'] else 'Vigente'})
        if action['undone'] or action['kind'] not in ('Similares', 'Rechazadas'):
            continue
        for ident in by_action.get(action['id'], []):
            candidate = by_id.get(ident)
            if not candidate:
                continue
            pair = {'ID decisión': action['id'], 'ID referencia': anchor['id'], 'Nombre referencia': anchor['original'],
                    'SKU referencia': original_ref(anchor), 'ID candidato': ident, 'Nombre candidato': candidate['original'],
                    'SKU candidato': original_ref(candidate), 'Fecha': action['created']}
            (similar if action['kind'] == 'Similares' else rejected).append(pair)
    for review in reviews:
        record = by_id[review['record_id']]
        history.append({'Tipo': 'Revisión', 'ID decisión': review['id'], 'ID registro': record['id'],
                        'Nombre original': record['original'], 'ID maestro': review['product_id'],
                        'Decisión': review['decision'], 'Procedencia': review['origin'],
                        'ID revisión de origen': review['source_review_id'], 'Fecha': review['created'],
                        'Estado': 'Actual' if latest[record['id']]['id'] == review['id'] else 'Histórica'})
        if review['decision'] == 'Rechazada' and latest[record['id']]['id'] == review['id']:
            target = products.get(review['product_id'], {})
            rejected.append({'ID decisión': review['id'], 'ID referencia': record['id'], 'Nombre referencia': record['original'],
                             'SKU referencia': original_ref(record), 'Nombre candidato': target.get('name', ''),
                             'Fecha': review['created']})

    summary = [
        ('Registros originales', len(records), 'Filas del lote, incluidas las repetidas.'),
        ('Productos maestros confirmados', len(counts), 'Maestros activos con asignación humana vigente en este lote.'),
        ('Registros vinculados', len(confirmed), 'Registros con asignación humana vigente, incluidos maestros nuevos.'),
        ('Productos similares pero diferentes', len({p[k] for p in similar for k in ('ID referencia', 'ID candidato')}),
         'Registros distintos en relaciones similares vigentes, sin fusionarlos.'),
        ('Relaciones rechazadas', len(rejected), 'Relaciones rechazadas vigentes.'),
        ('Registros pendientes de revisión', len(pending), 'Sin asignación humana vigente, incluidas asociaciones solo reutilizadas.'),
    ]
    original_cols = ORIGINAL_COLUMNS + sorted({k for row in originals for k in row if k.startswith('Origen · ')})
    result = OrderedDict([
        ('Resumen', pd.DataFrame(summary, columns=['Indicador', 'Cantidad', 'Criterio'])),
        ('Catálogo normalizado', frame(catalog, CAT_COLUMNS)),
        ('Registros originales', frame(originals, original_cols)),
        ('Equivalencias confirmadas', frame(links, LINK_COLUMNS)),
        ('Productos similares pero diferentes', frame(similar, PAIR_COLUMNS)),
        ('Relaciones rechazadas', frame(rejected, PAIR_COLUMNS)),
        ('Pendientes de revisión', frame(pending, ['ID registro', 'Fila', 'Nombre original', 'Referencia original', 'Estado'])),
        ('Historial de decisiones', frame(history, HISTORY_COLUMNS)),
    ])
    for key in ('Productos similares pero diferentes', 'Relaciones rechazadas', 'Historial de decisiones'):
        result[key]['Fecha'] = pd.to_datetime(result[key]['Fecha'], errors='coerce', utc=True).dt.tz_convert(None)
    result.update(consolidation_frames(result))
    return result


def excel_from_frames(frames):
    book = Workbook()
    book.remove(book.active)
    for label, sheet_name in SHEETS.items():
        data = frames[label]
        sheet = book.create_sheet(sheet_name)
        sheet.append(list(data.columns))
        for values in data.itertuples(index=False, name=None):
            cleaned = [None if pd.isna(v) else v.to_pydatetime() if isinstance(v, pd.Timestamp) else v for v in values]
            sheet.append(cleaned)
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                elif cell.is_date:
                    cell.number_format = 'yyyy-mm-dd hh:mm'
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        sheet.sheet_view.showGridLines = False
        sheet.row_dimensions[1].height = 28
        for cell in sheet[1]:
            cell.fill = PatternFill('solid', fgColor='102A43')
            cell.font = Font(name='Calibri', bold=True, color='FFFFFF')
            cell.alignment = Alignment(vertical='center', wrap_text=True)
        for col in sheet.columns:
            length = max((len(str(c.value)) if c.value is not None else 0 for c in col), default=0)
            sheet.column_dimensions[get_column_letter(col[0].column)].width = min(64, max(14, length + 2))
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def workbook(db, batch):
    return excel_from_frames(catalog_frames(db, batch))
