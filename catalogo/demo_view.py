from .example_data import EXAMPLE_NAME, import_example
"""Business-facing demonstration workflow."""
import json
from collections import Counter

import pandas as pd
import streamlit as st

from . import lineage
from .result_view import download_result, show_result
from .group_store import blocked_pairs, decide, undo, undo_review
from .group_view import proposals, sync_selection, upload
from .standardizer import normalize, plain
from .views import batches


def explain(result):
    left, right = result['attributes'], result['candidate_attributes']
    shared = [f'{k}: {left[k]}' for k in sorted(left.keys() & right.keys())
              if plain(str(left[k])).strip() == plain(str(right[k])).strip()]
    if result['reviewable']:
        why = ('los nombres normalizados coinciden' if result['exact'] else
               'la referencia coincide en el contexto disponible' if result['reference_verified'] else
               'el tipo y las características disponibles son compatibles')
        st.write('Se propone revisar porque ' + why + '.')
    elif result['reason'] == 'Conflicto con otro candidato del grupo.':
        st.warning('Este producto entra en conflicto con otro candidato del grupo.')
    else:
        st.write('El análisis encontró información incompatible o insuficiente para unirlos.')
    st.write('**Nombres**')
    st.write('Los nombres normalizados coinciden.' if result['exact'] else
             'Hay semejanzas en el nombre o los datos técnicos. Revise la descripción completa.')
    st.caption(f"Similitud textual del nombre · {result['score']} %. No indica probabilidad de equivalencia.")
    st.write('**Referencia o SKU**')
    if result['reference_verified']:
        st.write('La referencia coincide y no presenta conflictos en el contexto disponible.')
    elif result['reference']:
        st.write('La referencia escrita coincide, pero su contexto requiere revisión.')
    else:
        st.write('No hay una referencia coincidente verificada.')
    st.write('**Características coincidentes**')
    st.write(' · '.join(shared) if shared else 'No se identificaron características comunes verificables.')
    if result['differences']:
        st.write('**Diferencias encontradas**')
        for key, values in sorted(result['differences'].items()):
            label = 'Redacción del nombre' if key == 'Descripción sin validar' else key
            st.write(f'{label} · {values[0] or "Sin indicar"} / {values[1] or "Sin indicar"}')
    if result['missing']:
        st.write('**Datos que faltan por comparar**')
        st.write(', '.join(sorted(result['missing'])))
    if not result['reviewable']:
        st.warning('No se pueden unir con la información disponible. Una diferencia de tipo, función o medida puede indicar dispositivos distintos.')
    elif result['differences'] or not result['eligible']:
        st.info('La redacción cambia. Revise los datos técnicos antes de confirmar que es el mismo producto.')
    else:
        st.caption('Los datos disponibles son compatibles. La decisión final requiere su revisión.')


def stage(db, payload):
    if payload['kind'] in ('undo', 'review', 'archive'):
        with db.connection() as conn:
            fn = {'undo': lineage.group_plan, 'review': lineage.derived_plan, 'archive': lineage.archive_plan}[payload['kind']]
            payload['token'] = fn(conn, payload['id'])['token']
    st.session_state['pending_action'] = payload
    st.rerun()


def preview_action(db):
    pending = st.session_state.get('pending_action')
    if not pending:
        return
    kind = pending['kind']
    try:
        with db.connection() as conn:
            if kind == 'undo':
                preview = lineage.group_plan(conn, pending['id'])
                affected = preview['records'] + preview['affected']
            elif kind == 'review':
                preview = lineage.plan(conn, [pending['id']])
                affected = preview['affected']
                affected += [dict(r) for r in conn.execute(
                    'SELECT v.id AS review_id,v.record_id,r.original,r.batch_id FROM reviews v '
                    'JOIN records r ON r.id=v.record_id WHERE v.id=?', (pending['id'],))]
                preview = lineage.derived_plan(conn, pending['id'])
            elif kind == 'archive':
                preview = lineage.archive_plan(conn, pending['id'])
                affected = preview['records'] + preview['affected']
            else:
                preview = None
                affected = [{'original': n} for n in pending['names']]
        if kind == 'bulk':
            label = {'Iguales': 'Mismo producto', 'Similares': 'Similares, pero diferentes',
                     'Rechazadas': 'No relacionados'}[pending['decision']]
            st.subheader('Confirmar decisión · ' + label)
        st.warning('Revise el impacto antes de continuar. Esta acción cambia decisiones o asociaciones.')
        if preview and preview['token'] != pending.get('token'):
            st.error('El impacto cambió desde que abrió esta revisión. Cierre y revise de nuevo.')
            if st.button('Cerrar revisión del impacto'):
                del st.session_state['pending_action']
                st.rerun()
            st.stop()
        if affected:
            st.write(f'**{len(affected)} registros para revisar**')
            for item in affected[:10]:
                st.write('• ' + item['original'] + (f" · Lote {item['batch_id']}" if item.get('batch_id') else '') +
                         (' · Procedencia anterior por verificar' if item.get('legacy') else ''))
            if len(affected) > 10:
                with st.expander('Ver todos los registros afectados'):
                    for item in affected[10:]:
                        st.write('• ' + item['original'] + (f" · Lote {item['batch_id']}" if item.get('batch_id') else ''))
        else:
            st.caption('No se encontraron asociaciones posteriores vigentes.')
        if kind in ('undo', 'review', 'archive'):
            st.caption('Los registros afectados volverán a pendientes cuando corresponda. El historial se conserva. Un maestro sin uso puede quedar archivado.')
        if st.button('Confirmar acción', type='primary', key='confirm_pending'):
            if kind == 'undo':
                undo(db, pending['id'], pending['token'])
            elif kind == 'review':
                lineage.invalidate_derived(db, pending['id'], pending['token'])
            elif kind == 'archive':
                lineage.archive_master(db, pending['id'], pending['token'])
            else:
                decide(db, pending['anchor'], pending['ids'], pending['decision'])
            del st.session_state['pending_action']
            st.session_state['notice'] = 'Acción registrada en el historial.'
            st.rerun()
        if st.button('Cancelar', key='cancel_pending'):
            del st.session_state['pending_action']
            st.rerun()
    except ValueError as exc:
        st.error(str(exc))
        if st.button('Cerrar revisión del impacto'):
            del st.session_state['pending_action']
            st.rerun()
    st.stop()


def history(db, batch):
    rows = db.query('SELECT v.id,v.record_id,v.decision,v.created,r.original,e.origin,d.source_review_id, '
                    'sr.batch_id AS source_batch '
                    'FROM reviews v JOIN records r ON r.id=v.record_id '
                    'LEFT JOIN alias_evidence e ON e.review_id=v.id '
                    'LEFT JOIN review_dependencies d ON d.derived_review_id=v.id '
                    'LEFT JOIN reviews sv ON sv.id=d.source_review_id LEFT JOIN records sr ON sr.id=sv.record_id '
                    'WHERE r.batch_id=? ORDER BY v.id DESC', (batch,))
    actions = db.query('SELECT a.id,a.kind,a.created,r.original AS anchor,u.id AS undone FROM group_actions a '
                       'JOIN records r ON r.id=a.anchor_id LEFT JOIN group_undos u ON u.action_id=a.id '
                       'WHERE r.batch_id=? ORDER BY a.id DESC', (batch,))
    if not rows and not actions:
        st.info('Todavía no hay decisiones registradas para este archivo.')
        return
    if rows:
        display = [{'Producto': r['original'], 'Decisión': r['decision'],
                    'Procedencia': (f"Confirmación del lote {r['source_batch']}" if r['source_batch'] else
                                    {'Usuario': 'Confirmación humana', 'Algoritmo': 'Reutilización anterior sin origen registrado'}.get(r['origin'], 'Revisión')),
                    'Fecha': r['created']} for r in rows]
        st.caption('Cada fila conserva la decisión y su procedencia, incluidas las revisiones posteriores.')
        st.dataframe(pd.DataFrame(display), hide_index=True, width='stretch')
    if actions:
        with st.expander('Decisiones de grupo'):
            for action in actions:
                members = db.query('SELECT r.original FROM group_members m JOIN records r ON r.id=m.record_id '
                                   'WHERE m.action_id=? ORDER BY r.id', (action['id'],))
                label = {'Iguales': 'Mismo producto', 'Similares': 'Similares, pero diferentes',
                         'Rechazadas': 'No relacionados'}[action['kind']]
                st.write(f"{label} · {action['created']}" + (' · Deshecha' if action['undone'] else ''))
                st.caption(action['anchor'] + ' · ' + ' / '.join(m['original'] for m in members))
    available = [a for a in actions if not a['undone']]
    if available:
        by_id = {a['id']: a for a in available}
        action = st.selectbox('Decisión para deshacer', list(by_id), format_func=lambda i:
            f"{by_id[i]['kind']} · {by_id[i]['created']} · {i}")
        if st.button('Revisar impacto de deshacer'):
            stage(db, {'kind': 'undo', 'id': action})
    derived = [r for r in rows if r['origin'] == 'Algoritmo' and r['decision'] in ('Aceptada', 'Nuevo')
               and r['id'] == next(x['id'] for x in rows if x['record_id'] == r['record_id'])]
    if derived:
        by_id = {r['id']: r for r in derived}
        selected = st.selectbox('Asociación reutilizada', list(by_id), format_func=lambda i: by_id[i]['original'])
        if st.button('Revisar impacto de invalidar asociación'):
            stage(db, {'kind': 'review', 'id': selected})


def questionable_reference_column(column):
    name = plain(column or '')
    return 'REFERENCIAL' in name and any(word in name for word in ('CATEGORIA', 'FAMILIA'))


def record_reference(record, reference_warning=False):
    if reference_warning:
        return 'Revisar columna de origen'
    return json.loads(record['attributes']).get('Referencia') or 'Sin referencia'


def difference_summary(result):
    differences = result['differences']
    technical = [k for k in differences if k != 'Descripción sin validar']
    parts = technical + (['Redacción del nombre'] if 'Descripción sin validar' in differences else [])
    if result['missing']:
        parts.append('Datos faltantes: ' + ', '.join(sorted(result['missing'])))
    return ' · '.join(parts) if parts else 'Sin diferencias detectadas'


def analysis_summary(db, batch, records, groups):
    pending = sum(r.get('decision') in (None, 'Pendiente') for r in records)
    candidates = sum(bool(g['members']) for g in groups)
    actions = db.query('SELECT a.kind FROM group_actions a JOIN records r ON r.id=a.anchor_id '
                       'LEFT JOIN group_undos u ON u.action_id=a.id WHERE r.batch_id=? AND u.id IS NULL', (batch,))
    counts = Counter(a['kind'] for a in actions)
    st.subheader('Resumen del análisis')
    columns = st.columns(3)
    for column, label, value in zip(columns, ('Registros importados', 'Grupos por revisar', 'Registros pendientes'),
                                    (len(records), candidates, pending)):
        column.metric(label, value)
    st.caption('Los grupos son propuestas. Los pendientes incluyen registros sin clasificar, aunque no tengan candidatos.')
    if actions:
        st.caption(f"Decisiones de grupo vigentes · Mismo producto: {counts['Iguales']} · "
                   f"Similares: {counts['Similares']} · No relacionados: {counts['Rechazadas']}")


def update_candidate(selection_key, widget_key, ident, verify_key):
    sync_selection(selection_key, widget_key, ident)
    st.session_state.pop(verify_key, None)


@st.dialog('Explicación del candidato')
def candidate_detail(record, assessment):
    st.write(f"**Fila {record['row_number']}** · {record['original']}")
    explain(assessment)
    if st.button('Cerrar explicación'):
        st.rerun()


def candidate_table(batch, group, words, reference_warning=False):
    anchor = group['anchor']
    members = [m for m in group['members'] if m['record']['id'] != anchor['id']]
    normalized = Counter(normalize(r['original'], words) for r in [anchor, *[m['record'] for m in members]])
    gid = group['id']
    st.markdown('### Producto de referencia')
    with st.container(border=True, key='reference_card'):
        st.write('**' + anchor['original'] + '**')
        st.caption(f"Fila {anchor['row_number']} · Referencia o SKU · {record_reference(anchor, reference_warning)}")
    st.markdown('### Candidatos encontrados')
    st.caption('Seleccione filas para preparar una decisión. Cada fila conserva su registro original.')
    repeated = sum(n - 1 for n in normalized.values() if n > 1)
    if repeated:
        st.info('Hay registros con la misma escritura normalizada. Se identifican por su fila y se conservan por separado.')
    selection_key = f'demo_selection_{batch}_{gid}'
    verify_key = f'verified_{batch}_{gid}'
    left, right = st.columns([1, 3])
    select_all = left.button('Seleccionar compatibles', key=f'all_{batch}_{gid}')
    clear = right.button('Limpiar selección', key=f'clear_{batch}_{gid}')
    chosen = set(st.session_state.get(selection_key, []))
    if select_all or clear:
        chosen = {m['record']['id'] for m in members if m['assessment']['eligible']} if select_all else set()
        st.session_state.pop(verify_key, None)
    st.session_state[selection_key] = sorted(chosen)
    page_size = 10
    pages = max(1, (len(members) + page_size - 1) // page_size)
    page = int(st.number_input('Página de candidatos', 1, pages, 1, key=f'demo_page_{batch}_{gid}')) if pages > 1 else 1
    widths = [0.8, 3.3, 1.6, 2.5, 1.1]
    with st.container(key='candidate_header'):
        header = st.columns(widths)
        for col, title in zip(header, ('Elegir', 'Nombre original', 'Referencia / SKU', 'Diferencias', 'Detalle')):
            col.markdown('**' + title + '**')
    for member in members[(page - 1) * page_size:page * page_size]:
        record = member['record']
        key = f"demo_{batch}_{gid}_{record['id']}"
        if select_all or clear or key not in st.session_state:
            st.session_state[key] = record['id'] in chosen
        with st.container(key=f'candidate_row_{record["id"]}'):
            cols = st.columns(widths, vertical_alignment='center')
            cols[0].checkbox(record['original'], key=key, label_visibility='collapsed',
                             on_change=update_candidate, args=(selection_key, key, record['id'], verify_key))
            cols[1].write(record['original'])
            suffix = ' · Misma escritura normalizada' if normalized[normalize(record['original'], words)] > 1 else ''
            cols[1].caption(f"Fila {record['row_number']}" + suffix)
            cols[2].write(record_reference(record, reference_warning))
            cols[3].caption(difference_summary(member['assessment']))
            if cols[4].button('Ver', key=f"detail_{key}", help='Consultar la explicación de esta fila'):
                candidate_detail(record, member['assessment'])
    return sorted(chosen), verify_key, members


def reset_demo_screen():
    epoch = st.session_state.get('screen_epoch', 0) + 1
    st.session_state.clear()
    st.session_state['screen_epoch'] = epoch


def show(db, example_data=None):
    st.title('Prototipo de análisis de catálogos')
    st.write('Analiza un catálogo, revisa posibles equivalencias y descarga el resultado en Excel.')
    st.button('COMENZAR DE CERO', type='primary', key='reset_demo_screen', on_click=reset_demo_screen)
    st.caption('Vuelve a la pantalla inicial. El historial almacenado se conserva.')
    st.info('Demostración pública. Utilice únicamente datos sintéticos y no cargue información confidencial.')
    st.subheader('1 · Cargar archivo')
    if example_data is not None:
        st.write('**Catálogo sintético de 1.500 registros**')
        st.download_button('Descargar catálogo de 1.500 registros', example_data, EXAMPLE_NAME,
                           mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        if st.button('Analizar catálogo sintético de 1.500 registros'):
            batch = import_example(db, example_data)
            st.session_state['ui_active_batch'] = batch
            st.rerun()
    active = st.session_state.get('ui_active_batch')
    with st.expander('Cargar otro Excel o CSV', expanded=active is None):
        upload(db)
    batch = st.session_state.get('ui_active_batch')
    if batch is None:
        st.info('Descarga el ejemplo o carga un archivo para comenzar.')
        return
    preview_action(db)
    records = db.records(batch)
    reference_column = db.query('SELECT reference_column FROM batches WHERE id=?', (batch,))[0]['reference_column']
    reference_warning = questionable_reference_column(reference_column)
    if reference_warning:
        st.warning(f'Este lote usa «{reference_column}» como referencia. Puede ser una categoría. '
                   'Los grupos actuales conservan esa selección. Para usar otra columna, cargue el archivo en un lote nuevo.')
    words = db.dictionary()
    groups = proposals(records, words, blocked_pairs(db))
    analysis_summary(db, batch, records, groups)
    st.subheader('2 · Revisar coincidencias')
    visible = [g for g in groups if g['members']]
    if visible:
        by_id = {g['id']: g for g in visible}
        gid = st.selectbox('Grupo para revisar', list(by_id), format_func=lambda i: by_id[i]['anchor']['original'][:85])
        group = by_id[gid]
        chosen, verify_key, members = candidate_table(batch, group, words, reference_warning)
        if group['excluded']:
            with st.expander('Comparaciones descartadas por el análisis'):
                for m in group['excluded']:
                    st.write(m['record']['original'])
                    explain(m['assessment'])
        st.markdown('### Tomar una decisión')
        if chosen:
            selected = [m['record'] for m in members if m['record']['id'] in chosen]
            with st.container(border=True):
                st.write('**Registros incluidos**')
                st.caption(f"Referencia · Fila {group['anchor']['row_number']} · {group['anchor']['original']}")
                for record in selected[:10]:
                    st.write(f"Fila {record['row_number']} · {record['original']}")
                if len(selected) > 10:
                    with st.expander(f'Ver los {len(selected) - 10} registros restantes'):
                        for record in selected[10:]:
                            st.write(f"Fila {record['row_number']} · {record['original']}")
        else:
            st.caption('Seleccione al menos un candidato para decidir junto con el producto de referencia.')
        verified = st.checkbox('He comprobado los productos seleccionados', key=verify_key)
        a, b, c = st.columns(3)
        decision = None
        if a.button('Mismo producto', disabled=not chosen or not verified, type='primary'):
            decision = 'Iguales'
        if b.button('Similares, pero diferentes', disabled=not chosen or not verified):
            decision = 'Similares'
        if c.button('No relacionados', disabled=not chosen):
            decision = 'Rechazadas'
        a.caption('Unir al mismo maestro.')
        b.caption('Mantener maestros distintos.')
        c.caption('Descartar esta relación.')
        if decision:
            names = [f"Fila {group['anchor']['row_number']} · {group['anchor']['original']}"] + [
                f"Fila {m['record']['row_number']} · {m['record']['original']}" for m in members
                if m['record']['id'] in chosen]
            stage(db, {'kind': 'bulk', 'anchor': group['anchor']['id'], 'ids': chosen,
                       'decision': decision, 'names': names})
    else:
        st.info('No quedan grupos con candidatos en este archivo. Consulte el historial o exporte los resultados.')
    st.subheader('3 · Consultar historial')
    st.caption('Revise las decisiones registradas, su origen o el impacto de deshacerlas.')
    with st.expander('Decisiones y procedencia'):
        history(db, batch)
    frames = show_result(db, batch)
    download_result(frames)
