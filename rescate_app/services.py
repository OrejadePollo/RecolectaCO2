import hashlib
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import openpyxl
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone

from .models import (
    CategoriaBanco,
    ConfiguracionBanco,
    ConstanciaESG,
    Donante,
    FactorEmision,
    LoteImportacion,
    RegistroAlimento,
)

MESES_ES = {
    'ENERO': 1, 'FEBRERO': 2, 'MARZO': 3, 'ABRIL': 4, 'MAYO': 5, 'JUNIO': 6,
    'JULIO': 7, 'AGOSTO': 8, 'SEPTIEMBRE': 9, 'SETIEMBRE': 9, 'OCTUBRE': 10,
    'NOVIEMBRE': 11, 'DICIEMBRE': 12,
}

SKIP_EMPRESAS = {'SALDO INICIAL', 'TOTAL INGRESO', 'TOTAL', 'TOTALES', 'SUBTOTAL'}

CO2_EXPR = ExpressionWrapper(
    F('peso_kg') * F('categoria_banco__factor_emision__factor_kg_co2_por_kg'),
    output_field=DecimalField(max_digits=16, decimal_places=3),
)


def normalizar_texto(val):
    if val is None:
        return ''
    return re.sub(r'\s+', ' ', str(val).strip().upper())


def obtener_config_banco():
    config, _ = ConfiguracionBanco.objects.get_or_create(
        pk=1,
        defaults={
            'nombre_comercial': 'Banco de Alimentos de Veracruz',
            'cargo_firmante': 'Dirección Operativa',
        },
    )
    return config


def inicializar_datos():
    factores_base = [
        ('Frutas y verduras', Decimal('0.85'), 'EPA WARM', '2026'),
        ('Lácteos', Decimal('3.20'), 'IPCC / DEFRA', '2026'),
        ('Panadería', Decimal('1.40'), 'EPA WARM', '2026'),
        ('Carnes y embutidos', Decimal('14.50'), 'IPCC / FAO', '2026'),
        ('Abarrotes', Decimal('1.80'), 'INECC / SEMARNAT', '2026'),
        ('Alimentos preparados', Decimal('2.50'), 'FAO / EPA WARM', '2026'),
        ('Otros', Decimal('1.10'), 'Promedio literatura GEI', '2026'),
    ]
    mapa_factores = {}
    for cat, factor, fuente, vig in factores_base:
        obj, _ = FactorEmision.objects.get_or_create(
            categoria=cat,
            defaults={
                'factor_kg_co2_por_kg': factor,
                'fuente': fuente,
                'vigencia': vig,
            },
        )
        mapa_factores[cat] = obj

    categorias_bamx = [
        (1, 'BASICOS', 'BASICOS', 'Otros', True),
        (2, 'LACTEOS', 'LACTEOS', 'Lácteos', True),
        (3, 'ENLATADOS', 'ENLATADOS', 'Otros', True),
        (4, 'BEBIDAS', 'BEBIDAS', 'Otros', True),
        (5, 'PAN, GALLETAS Y CEREALES', 'PAN GALLETAS Y CEREALES', 'Panadería', True),
        (6, 'ABARROTES', 'ABARROTES', 'Abarrotes', True),
        (7, 'DULCES Y CHOCOLATES', 'DULCES Y CHOCOLATES', 'Otros', True),
        (8, 'HIGIENICOS', 'HIGIENICOS', 'Otros', False),
        (9, 'CARNICOS', 'CARNICOS', 'Carnes y embutidos', True),
        (10, 'VERDURA', 'VERDURA', 'Frutas y verduras', True),
        (11, 'VARIOS', 'VARIOS', 'Otros', True),
    ]
    for orden, nombre, codigo, factor_nombre, es_alimento in categorias_bamx:
        CategoriaBanco.objects.get_or_create(
            codigo_excel=codigo,
            defaults={
                'nombre': nombre,
                'factor_emision': mapa_factores[factor_nombre],
                'es_alimento': es_alimento,
                'orden': orden,
            },
        )

    obtener_config_banco()

    if not User.objects.exists():
        User.objects.create_superuser('admin', 'admin@rescateco2.org', 'rescate2026')


def calcular_resumen_esg(registros_qs):
    registros_alimentos = registros_qs.filter(categoria_banco__es_alimento=True)
    registros_no_alimentos = registros_qs.filter(categoria_banco__es_alimento=False)

    totales_alimentos = registros_alimentos.aggregate(kg=Sum('peso_kg'), co2=Sum(CO2_EXPR))
    peso_alimentos_kg = Decimal(totales_alimentos['kg'] or 0).quantize(Decimal('0.001'))
    peso_alimentos_ton = (peso_alimentos_kg / Decimal('1000')).quantize(Decimal('0.0001'))
    peso_no_alimentos_kg = Decimal(registros_no_alimentos.aggregate(kg=Sum('peso_kg'))['kg'] or 0).quantize(Decimal('0.001'))
    co2_evitado_kg = Decimal(totales_alimentos['co2'] or 0).quantize(Decimal('0.001'))
    co2_evitado_ton = (co2_evitado_kg / Decimal('1000')).quantize(Decimal('0.0001'))
    total_lotes = registros_qs.count()

    raciones_estimadas = int(round(float(peso_alimentos_kg) / 0.40)) if peso_alimentos_kg > 0 else 0
    arboles_equivalentes = int(round(float(co2_evitado_kg) / 21.0)) if co2_evitado_kg > 0 else 0
    km_auto_equivalentes = int(round(float(co2_evitado_kg) / 0.192)) if co2_evitado_kg > 0 else 0

    fechas = list(registros_qs.values_list('fecha', flat=True))
    fecha_min = min(fechas) if fechas else None
    fecha_max = max(fechas) if fechas else None

    agregado_banco = {
        row['categoria_banco_id']: (float(row['kg'] or 0), float(row['co2'] or 0))
        for row in registros_alimentos.values('categoria_banco_id').annotate(kg=Sum('peso_kg'), co2=Sum(CO2_EXPR))
    }
    desglose = []
    for cb in CategoriaBanco.objects.select_related('factor_emision').filter(es_alimento=True):
        peso, co2 = agregado_banco.get(cb.id, (0.0, 0.0))
        if peso > 0:
            desglose.append({
                'categoria_banco': cb.nombre,
                'grupo_emision': cb.factor_emision.categoria,
                'factor': float(cb.factor_emision.factor_kg_co2_por_kg),
                'fuente': cb.factor_emision.fuente,
                'vigencia': cb.factor_emision.vigencia,
                'peso_kg': round(peso, 3),
                'peso_ton': round(peso / 1000.0, 4),
                'co2_kg': round(co2, 3),
            })

    return {
        'total_lotes': total_lotes,
        'peso_alimentos_kg': peso_alimentos_kg,
        'peso_alimentos_ton': peso_alimentos_ton,
        'peso_no_alimentos_kg': peso_no_alimentos_kg,
        'co2_evitado_kg': co2_evitado_kg,
        'co2_evitado_ton': co2_evitado_ton,
        'raciones_estimadas': raciones_estimadas,
        'arboles_equivalentes': arboles_equivalentes,
        'km_auto_equivalentes': km_auto_equivalentes,
        'fecha_min': fecha_min,
        'fecha_max': fecha_max,
        'desglose': desglose,
    }


def emitir_constancia_esg(donante, registros_qs, usuario):
    resumen = calcular_resumen_esg(registros_qs)
    if resumen['total_lotes'] == 0:
        raise ValueError('No existen lotes activos para este donante en el periodo seleccionado.')

    config = obtener_config_banco()
    anio = date.today().year

    with transaction.atomic():
        prefijo = f"BAMX-VER-ESG-{anio}-"
        consecutivo = ConstanciaESG.objects.filter(folio__startswith=prefijo).count() + 1
        folio = f"{prefijo}{consecutivo:04d}"
        while ConstanciaESG.objects.filter(folio=folio).exists():
            consecutivo += 1
            folio = f"{prefijo}{consecutivo:04d}"

        sello_raw = (
            f"{folio}|{donante.id}|{resumen['fecha_min']}|{resumen['fecha_max']}|"
            f"{resumen['peso_alimentos_kg']}|{resumen['co2_evitado_kg']}|{timezone.now().isoformat()}"
        )
        codigo_verificacion = hashlib.sha256(sello_raw.encode('utf-8')).hexdigest()[:16].upper()

        constancia = ConstanciaESG.objects.create(
            folio=folio,
            codigo_verificacion=codigo_verificacion,
            donante=donante,
            donante_nombre_operativo=donante.nombre,
            donante_razon_social=donante.razon_social,
            donante_rfc=donante.rfc,
            banco_nombre_comercial=config.nombre_comercial,
            banco_razon_social=config.razon_social,
            banco_rfc=config.rfc,
            banco_domicilio=config.domicilio_fiscal,
            banco_donataria=config.donataria_autorizada,
            banco_firmante_nombre=config.nombre_firmante,
            banco_firmante_cargo=config.cargo_firmante,
            periodo_desde=resumen['fecha_min'],
            periodo_hasta=resumen['fecha_max'],
            total_lotes=resumen['total_lotes'],
            peso_alimentos_kg=resumen['peso_alimentos_kg'],
            peso_alimentos_ton=resumen['peso_alimentos_ton'],
            peso_no_alimentos_kg=resumen['peso_no_alimentos_kg'],
            co2_evitado_kg=resumen['co2_evitado_kg'],
            co2_evitado_ton=resumen['co2_evitado_ton'],
            raciones_estimadas=resumen['raciones_estimadas'],
            arboles_equivalentes=resumen['arboles_equivalentes'],
            km_auto_equivalentes=resumen['km_auto_equivalentes'],
            desglose_json=resumen['desglose'],
            emitida_por=usuario if (usuario and usuario.is_authenticated) else None,
            estado='VIGENTE',
        )
    return constancia


def _parse_dia(val, default_year, default_month):
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s:
        return None
    m_iso = re.match(r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$', s)
    if m_iso:
        return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
    m_dm = re.match(r'^(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?$', s)
    if m_dm:
        d, mo = int(m_dm.group(1)), int(m_dm.group(2))
        y = int(m_dm.group(3)) if m_dm.group(3) else default_year
        if y < 100:
            y += 2000
        return date(y, mo, d)
    return None


def _detectar_periodo(ws, archivo_nombre):
    for r in range(1, 3):
        for c in range(1, 16):
            v = ws.cell(r, c).value
            if isinstance(v, datetime):
                return v.year, v.month
            if isinstance(v, date):
                return v.year, v.month

    texto_busqueda = normalizar_texto(archivo_nombre)
    for r in range(1, 3):
        for c in range(1, 16):
            val = ws.cell(r, c).value
            if val:
                texto_busqueda += ' ' + normalizar_texto(val)

    anio = date.today().year
    m_anio = re.search(r'(20\d{2})', texto_busqueda)
    if m_anio:
        anio = int(m_anio.group(1))

    mes = date.today().month
    for nombre_mes, num_mes in MESES_ES.items():
        if nombre_mes in texto_busqueda:
            mes = num_mes
            break
    return anio, mes


def _resolver_categoria_banco(codigo_norm, factor_otros):
    cat = CategoriaBanco.objects.select_related('factor_emision').filter(codigo_excel=codigo_norm).first()
    if cat:
        return cat

    alias_factor = {
        'FRUTAS Y VERDURAS': 'Frutas y verduras',
        'VERDURAS': 'Frutas y verduras',
        'FRUTA Y VERDURA': 'Frutas y verduras',
        'PANADERIA': 'Panadería',
        'PAN': 'Panadería',
        'CARNES': 'Carnes y embutidos',
        'CARNES Y EMBUTIDOS': 'Carnes y embutidos',
        'ALIMENTOS PREPARADOS': 'Alimentos preparados',
        'LACTEO': 'Lácteos',
    }
    factor_asignado = factor_otros
    if codigo_norm in alias_factor:
        factor_asignado = FactorEmision.objects.filter(categoria=alias_factor[codigo_norm]).first() or factor_otros

    siguiente_orden = (CategoriaBanco.objects.count() or 11) + 1
    cat, _ = CategoriaBanco.objects.get_or_create(
        codigo_excel=codigo_norm,
        defaults={
            'nombre': codigo_norm,
            'factor_emision': factor_asignado,
            'es_alimento': True,
            'orden': siguiente_orden,
        },
    )
    return cat


def _calcular_hash_archivo(archivo_subido):
    archivo_subido.seek(0)
    hasher = hashlib.sha256()
    for chunk in archivo_subido.chunks():
        hasher.update(chunk)
    archivo_subido.seek(0)
    return hasher.hexdigest()


def anular_lote_importacion(lote, usuario, motivo):
    if lote.estado == 'ANULADO':
        return 0
    with transaction.atomic():
        cantidad = lote.registros.filter(activo=True).update(activo=False, clave_unica=None)
        lote.estado = 'ANULADO'
        lote.anulado_por = usuario if (usuario and usuario.is_authenticated) else None
        lote.fecha_anulacion = timezone.now()
        lote.motivo_anulacion = (motivo or '').strip() or 'Anulado por el administrador'
        lote.save()
    return cantidad


def importar_excel_entradas(archivo_subido, usuario=None):
    inicializar_datos()

    archivo_hash = _calcular_hash_archivo(archivo_subido)
    duplicado = LoteImportacion.objects.filter(archivo_hash=archivo_hash, estado='ACTIVO').first()
    if duplicado:
        raise ValueError(
            f'Este archivo exacto ya fue importado y se encuentra activo '
            f'("{duplicado.archivo_nombre}" cargado el {duplicado.fecha_carga:%d/%m/%Y %H:%M}). '
            f'Si necesitas volver a cargarlo, primero anula esa importación.'
        )

    wb = openpyxl.load_workbook(archivo_subido, data_only=True)

    ws = None
    hoja_nombre = ''
    for name in wb.sheetnames:
        if normalizar_texto(name) == 'ENTRADAS':
            ws = wb[name]
            hoja_nombre = name
            break
    if ws is None:
        for name in wb.sheetnames:
            cand = wb[name]
            for r in range(1, 10):
                row_vals = [normalizar_texto(cand.cell(r, c).value) for c in range(1, 20)]
                if 'EMPRESA' in row_vals or 'DONANTE' in row_vals:
                    ws = cand
                    hoja_nombre = name
                    break
            if ws is not None:
                break

    if ws is None:
        raise ValueError('No se encontró la hoja "ENTRADAS" ni una tabla con la columna "EMPRESA".')

    anio_periodo, mes_periodo = _detectar_periodo(ws, archivo_subido.name)
    periodo_date = date(anio_periodo, mes_periodo, 1)

    header_row = None
    for r in range(1, 12):
        row_norms = [normalizar_texto(ws.cell(r, c).value) for c in range(1, 25)]
        if 'EMPRESA' in row_norms or 'DONANTE' in row_norms:
            header_row = r
            break

    if header_row is None:
        raise ValueError('No se encontró la fila de encabezados (EMPRESA / DIA / categorías).')

    col_etq = None
    col_dia = None
    col_emp = None
    cols_categorias = []

    for c in range(1, ws.max_column + 1):
        h = normalizar_texto(ws.cell(header_row, c).value)
        if h == 'ETIQUETA':
            col_etq = c
        elif h in ('DIA', 'DÍA', 'FECHA'):
            col_dia = c
        elif h in ('EMPRESA', 'DONANTE'):
            col_emp = c
        elif col_emp is not None:
            if h in ('', 'SUMA', 'TOTAL', 'TOTAL DEL DIA', 'TOTAL DEL DÍA'):
                break
            cols_categorias.append((c, h))

    if not cols_categorias:
        raise ValueError('No se detectaron columnas de categorías después de la columna EMPRESA.')

    factor_otros = FactorEmision.objects.get(categoria='Otros')
    mapa_cat_col = [(c_idx, _resolver_categoria_banco(cod_norm, factor_otros)) for c_idx, cod_norm in cols_categorias]

    creados = 0
    actualizados = 0
    total_kg = Decimal('0.000')
    total_co2 = Decimal('0.000')
    donantes_cache = {d.nombre_normalizado: d for d in Donante.objects.all()}
    seq_counter = defaultdict(int)
    current_date = None

    with transaction.atomic():
        lote = LoteImportacion.objects.create(
            archivo_nombre=archivo_subido.name,
            archivo_hash=archivo_hash,
            hoja=hoja_nombre,
            periodo_mes=periodo_date,
            usuario=usuario if (usuario and usuario.is_authenticated) else None,
            estado='ACTIVO',
        )

        for r in range(header_row + 1, ws.max_row + 1):
            if col_dia:
                dia_raw = ws.cell(r, col_dia).value
                if dia_raw is not None and str(dia_raw).strip() != '':
                    parsed = _parse_dia(dia_raw, anio_periodo, mes_periodo)
                    if parsed:
                        current_date = parsed

            emp_raw = ws.cell(r, col_emp).value
            if emp_raw is None or str(emp_raw).strip() == '':
                continue
            emp_norm = normalizar_texto(emp_raw)
            if emp_norm in SKIP_EMPRESAS or current_date is None:
                continue

            etq_clean = normalizar_texto(ws.cell(r, col_etq).value) if col_etq else ''

            celdas_validas = []
            for c_idx, cat_banco in mapa_cat_col:
                raw_v = ws.cell(r, c_idx).value
                if raw_v is None:
                    continue
                s_v = str(raw_v).strip()
                if not s_v:
                    continue
                try:
                    peso = Decimal(s_v).quantize(Decimal('0.001'))
                except InvalidOperation:
                    continue
                if peso > 0:
                    celdas_validas.append((cat_banco, peso))

            if not celdas_validas:
                continue

            donante = donantes_cache.get(emp_norm)
            if donante is None:
                donante, _ = Donante.objects.get_or_create(
                    nombre_normalizado=emp_norm,
                    defaults={'nombre': emp_norm},
                )
                donantes_cache[emp_norm] = donante

            for cat_banco, peso in celdas_validas:
                key_seq = (current_date.isoformat(), emp_norm, cat_banco.codigo_excel)
                seq_counter[key_seq] += 1
                seq = seq_counter[key_seq]
                clave_unica = f"{current_date.isoformat()}|{emp_norm}|{cat_banco.codigo_excel}|{seq}"

                _, was_created = RegistroAlimento.objects.update_or_create(
                    clave_unica=clave_unica,
                    defaults={
                        'fecha': current_date,
                        'etiqueta': etq_clean,
                        'donante': donante,
                        'categoria_banco': cat_banco,
                        'peso_kg': peso,
                        'secuencia_dia': seq,
                        'origen': 'EXCEL',
                        'lote_importacion': lote,
                        'activo': True,
                        'observaciones': f"Importado de {archivo_subido.name} (Fila {r})",
                    },
                )

                if was_created:
                    creados += 1
                else:
                    actualizados += 1

                total_kg += peso
                if cat_banco.es_alimento:
                    total_co2 += (peso * cat_banco.factor_emision.factor_kg_co2_por_kg)

        lote.registros_creados = creados
        lote.registros_actualizados = actualizados
        lote.total_kg_importados = total_kg.quantize(Decimal('0.001'))
        lote.total_co2_importado = total_co2.quantize(Decimal('0.001'))
        lote.save()

    return {
        'lote': lote,
        'creados': creados,
        'actualizados': actualizados,
        'total_kg': float(total_kg),
        'total_co2': float(total_co2),
    }