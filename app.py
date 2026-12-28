from pathlib import Path
from io import BytesIO

import pandas as pd

import streamlit as st

from catalogo.db import Database
from catalogo import demo_view

ROOT = Path(__file__).resolve().parent
st.set_page_config(page_title='Prototipo de análisis de catálogos', layout='wide', initial_sidebar_state='collapsed')
st.markdown('''<style>
    h1,h2,h3 {color:#102A43;}
    [data-testid="stMainBlockContainer"] {max-width:1100px; padding-top:2.5rem;}
    [data-testid="stFileUploader"] {border-radius:10px;}
    .stButton button, .stDownloadButton button {border-radius:8px;}
    [data-testid="stExpander"] {border-radius:10px;}
    [data-testid="stMetric"] {background:#EFF6F7; border:1px solid #D5E6E8;
        border-radius:10px; padding:14px 18px;}
    .st-key-reference_card {border-left:4px solid #087F8C; background:#F3F8FA;}
    .st-key-candidate_header {background:#E7F1F3; border-radius:8px; padding:10px 12px;}
    [class*="st-key-candidate_row_"] {border-bottom:1px solid #DCE5EA; padding:10px 12px;}
    [class*="st-key-candidate_row_"]:hover {background:#F4F8FA;}
    header[data-testid="stHeader"] {background:transparent;}
    [data-testid="stToolbar"] {visibility:hidden;}
</style>''', unsafe_allow_html=True)
st.info('Demostración pública. Utilice únicamente datos sintéticos y no cargue información confidencial.')
sample = BytesIO()
sample_frame = pd.DataFrame({'Producto': [
    'GASA ESTERIL 10X10 CM', 'GASA 10 X 10 CM ESTERIL',
    'GASA ESTERIL 10X20 CM', 'SONDA PARA SUCCION N8',
    'SONDA PARA SUCCION N16', 'MASCARA DE VENTURI ADULTO',
    'CANULA NASAL ADULTO'
]})
sample_frame.to_excel(sample, index=False, sheet_name='Ejemplo')
st.download_button('Descargar ejemplo sintético', sample.getvalue(),
                   'ejemplo_sintetico.xlsx',
                   mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
db = Database(ROOT / 'data' / 'prototipo_demo.sqlite3')
if st.button('Cargar catálogo sintético de ejemplo'):
    batch = db.import_batch('ejemplo_sintetico.xlsx', 'Ejemplo', 'Producto', sample_frame, sample.getvalue())
    st.session_state['group_batch'] = batch
    st.rerun()
demo_view.show(db)
