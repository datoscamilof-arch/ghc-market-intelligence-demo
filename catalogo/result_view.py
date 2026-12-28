import streamlit as st

from .group_export import SHEETS, catalog_frames, excel_from_frames


def show_result(db, batch):
    frames = catalog_frames(db, batch)
    summary = frames['Resumen']
    counts = dict(zip(summary['Indicador'], summary['Cantidad']))
    st.subheader('4 · Resultado del catálogo')
    st.write('Consulta cómo quedará organizado tu catálogo antes de descargar el archivo Excel.')
    labels = ['Registros originales', 'Productos maestros confirmados', 'Registros vinculados',
              'Productos similares pero diferentes', 'Relaciones rechazadas', 'Registros pendientes de revisión']
    for start in range(0, len(labels), 3):
        for col, label in zip(st.columns(3), labels[start:start + 3]):
            col.metric(label, int(counts[label]))
    if frames['Equivalencias confirmadas'].empty:
        st.info('No hay equivalencias confirmadas individualmente. Los registros sin asignación se muestran pendientes.')
    st.caption('Solo las asignaciones confirmadas por una persona se agrupan. Los vínculos reutilizados sin confirmación individual quedan pendientes en esta exportación.')
    selected = st.selectbox('Vista previa de hojas', list(SHEETS), index=1, key=f'result_sheet_{batch}')
    st.caption(f'{len(frames[selected])} filas · Hoja Excel: {SHEETS[selected]}')
    st.dataframe(frames[selected], hide_index=True, width='stretch', height=400)
    return frames


def download_result(frames):
    st.subheader('5 · Exportar resultados')
    st.caption('El Excel contiene las hojas de la vista previa, incluida la consolidación y su detalle, con filtros y encabezados congelados.')
    st.download_button('Descargar catálogo en Excel', excel_from_frames(frames),
                       'catalogo_normalizado.xlsx', type='primary',
                       mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
