"""Asigna gestor a la base Profuturo (hoja de regularización: un renglón por trámite) y genera data/profuturo.json.

Uso:
  python3 tools/build_profuturo.py profuturo_asignacion_2027.xlsx data/municipios.topo.json data/inmuebles.json data/axa.json data/profuturo.json [salida.xlsx]

Con salida.xlsx, copia el Excel agregando la columna "GESTOR 2027" junto a los datos (edita el XML para no tocar formatos ni fórmulas).

Agrupa los trámites por inmueble (columna #) y asigna gestor, en este orden:
  1. REGLAS_PROFUTURO (y las reglas por estado ya acordadas para AXA).
  2. municipio: el gestor que ya atiende ese municipio en BBVA o AXA.
  3. estado: si en ese estado hay un solo gestor.
  4. cercania: el gestor del municipio atendido más cercano dentro del estado.
  5. PENDIENTE: estado sin gestor.
"""
import os, sys, json, math, collections, warnings, re, zipfile
import openpyxl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_axa import N, STATES, REGLAS_AXA
warnings.filterwarnings('ignore')

STATES_P = dict(STATES, **{'SAN LUIS POTOSI': 'SAN LUIS POTOSI', 'YUCATAN': 'YUCATAN'})
CITY_P = {'PACHUCA': 'PACHUCA DE SOTO', 'OAXACA': 'OAXACA DE JUAREZ', 'TUXTLA': 'TUXTLA GUTIERREZ',
          'VILLAHERMOSA': 'CENTRO', 'LEON': 'LEON'}
# Asignaciones fijas para Profuturo. Clave: 2 dígitos = estado, 5 dígitos = municipio.
REGLAS_PROFUTURO = dict(REGLAS_AXA)

def main(xlsx, topo_path, bbva_path, axa_path, out_path, xlsx_out=None):
    topo = json.load(open(topo_path, encoding='utf-8'))
    P = {g['properties']['id']: g['properties'] for g in topo['objects']['mun']['geometries']}
    byst = collections.defaultdict(dict)
    for p in P.values(): byst[N(p['s'])][N(p['n'])] = p['id']
    mun_g = collections.defaultdict(collections.Counter); edo_g = collections.defaultdict(collections.Counter)
    for path in (bbva_path, axa_path):
        d = json.load(open(path, encoding='utf-8')); C = {c: i for i, c in enumerate(d['cols'])}
        for r in d['rows']:
            cve, g = r[C['cve']], r[C['gestor']]
            if cve and g and g != 'PENDIENTE': mun_g[cve][g] += 1; edo_g[cve[:2]][g] += 1
    cols = d['cols']
    def km(a, b):
        pa, pb = P[a], P[b]; t = math.pi / 180
        h = math.sin((pb['cy'] - pa['cy']) * t / 2) ** 2 + math.cos(pa['cy'] * t) * math.cos(pb['cy'] * t) * math.sin((pb['cx'] - pa['cx']) * t / 2) ** 2
        return 2 * 6371 * math.asin(math.sqrt(h))
    def assign(cve):
        for k in (cve, cve[:2]):
            if k in REGLAS_PROFUTURO: return REGLAS_PROFUTURO[k], 'regla'
        if cve in mun_g: return mun_g[cve].most_common(1)[0][0], 'municipio'
        gs = edo_g.get(cve[:2])
        if not gs: return 'PENDIENTE', 'sin gestor en el estado'
        if len(gs) == 1: return next(iter(gs)), 'estado'
        near = min((m for m in mun_g if m[:2] == cve[:2]), key=lambda m: km(cve, m))
        return mun_g[near].most_common(1)[0][0], f'cercania ({P[near]["n"]}, {round(km(cve, near))} km)'

    ws = openpyxl.load_workbook(xlsx, read_only=True, data_only=True).worksheets[0]
    inm = collections.OrderedDict(); row_num = {}
    for i, r in enumerate(ws.iter_rows(min_row=4, values_only=True), start=4):
        if not isinstance(r[0], (int, float)) or not r[1]: continue
        row_num[i] = int(r[0])
        x = inm.setdefault(int(r[0]), {'nombre': str(r[1]).strip(), 'estado': r[5], 'mun': r[6], 'n': 0, 'imp': 0, 'areas': collections.Counter()})
        x['n'] += 1; x['areas'][r[2]] += 1
        if isinstance(r[7], (int, float)): x['imp'] += r[7]
    rows, report, gest = [], [], {}
    for num, x in inm.items():
        st = N(x['estado']); st = STATES_P.get(st, st)
        mu = N(x['mun']); mu = CITY_P.get(mu, mu)
        cve = byst.get(st, {}).get(mu, '')
        g, how = assign(cve) if cve else ('PENDIENTE', 'municipio no reconocido')
        gest[num] = g
        report.append((num, x['nombre'], x['estado'], P[cve]['n'] if cve else '?', g, how))
        areas = ', '.join(f'{a} {n}' for a, n in x['areas'].most_common())
        rec = {'id': f'PRO-{num:02d}', 'nombre': f'Profuturo {x["nombre"].title()}', 'tipo': 'SUCURSAL',
               'proyecto': 'PROFUTURO REGULARIZACIÓN', 'estatus': 'POR REGULARIZAR', 'cr': str(num), 'gestor': g,
               'nota': f'{x["n"]} trámites · ${x["imp"]:,.0f} sin IVA', 'cve': cve, 'direccion': f'Trámites: {areas}',
               'subclas': '', 'division': '', 'estado_xls': str(x['estado']), 'mun_xls': str(x['mun']), 'gestor_xls': ''}
        rows.append([rec.get(c, '') for c in cols if c not in ('cliente', 'criterio')] + ['PROFUTURO', how])
    out_cols = [c for c in cols if c not in ('cliente', 'criterio')] + ['cliente', 'criterio']
    json.dump({'cols': out_cols, 'rows': rows, 'fuente': 'Profuturo · cotización regularización'},
              open(out_path, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    for x in report: print('\t'.join(map(str, x)))
    if xlsx_out: write_xlsx(xlsx, xlsx_out, {i: gest[n] for i, n in row_num.items()})

def write_xlsx(src, dst, vals, hdr_row=3):
    """Agrega 'GESTOR 2027' en la columna siguiente a la última con datos del encabezado."""
    from build_axa import col_idx, col_name, xesc
    zin = zipfile.ZipFile(src); sf = 'xl/worksheets/sheet1.xml'
    sx = zin.read(sf).decode('utf-8')
    hdr = re.search(r'<row r="%d"[^>]*>(.*?)</row>' % hdr_row, sx, re.S).group(1)
    last = max(col_idx(c) for c in re.findall(r'<c r="([A-Z]+)%d"' % hdr_row, hdr)); newc = col_name(last + 1)
    lastc = col_name(last); textc = col_name(last - 1)
    def fix_row(m):
        row = m.group(0); rn = int(re.search(r' r="(\d+)"', row).group(1))
        if rn != hdr_row and rn not in vals: return row
        text = 'GESTOR 2027' if rn == hdr_row else vals[rn]
        ref = lastc if rn == hdr_row else textc  # estilo de texto (no el de moneda)
        sm = re.search(r'<c r="%s%d"[^>]*? s="(\d+)"' % (ref, rn), row)
        cell = f'<c r="{newc}{rn}"{f" s=\"{sm.group(1)}\"" if sm else ""} t="inlineStr"><is><t>{xesc(text)}</t></is></c>'
        row = row[:row.rfind('</row>')] + cell + '</row>'
        return re.sub(r' spans="\d+:\d+"', '', row, count=1)
    sx = re.sub(r'<row [^>]*?(?:/>|>.*?</row>)', fix_row, sx, flags=re.S)
    sx = sx.replace('</cols>', f'<col min="{last + 1}" max="{last + 1}" width="18" customWidth="1"/></cols>', 1)
    dm = re.search(r'<dimension ref="([A-Z]+\d+):([A-Z]+)(\d+)"/>', sx)
    if dm and col_idx(dm.group(2)) < last + 1:
        sx = sx.replace(dm.group(0), f'<dimension ref="{dm.group(1)}:{newc}{dm.group(3)}"/>')
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, sx.encode('utf-8') if item.filename == sf else zin.read(item.filename))

if __name__ == '__main__':
    main(*sys.argv[1:])
