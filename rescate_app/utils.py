import base64
import datetime
import hashlib
import io
import os
import re
from decimal import Decimal
from urllib.parse import urlencode
import openpyxl
import qrcode
from django.utils import timezone
from .models import (
    BitacoraAuditoria, CategoriaBanco, ConfiguracionBanco, Donante,
    LoteImportacion, RegistroAlimento
)


def obtener_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


def registrar_auditoria(request, accion, modulo, detalle, user_override=None):
    user = user_override or (request.user if getattr(request, 'user', None) and request.user.is_authenticated else None)
    username = user.username if user else 'Anonimo'
    rol = 'Administrador' if (user and user.is_staff) else ('Capturista' if user else 'Publico')
    BitacoraAuditoria.objects.create(
        usuario=user,
        username_snapshot=username,
        rol_usuario=rol,
        accion=accion,
        modulo=modulo,
        detalle=detalle,
        ip_address=obtener_ip(request) if request else ''
    )


def generar_qr_base64(url):
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#064e3b", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


_HOSTS_LOCALES = ('localhost', '127.0.0.1')


def _es_url_local(url):
    url_min = (url or '').lower()
    return any(h in url_min for h in _HOSTS_LOCALES)


def obtener_url_base_verificacion(request, *urls_guardadas):
    """URL base (sin diagonal final) para el QR y el enlace de verificación.

    Prioridad:
      1. Variable de entorno URL_BASE_VERIFICACION, si existe.
      2. La primera URL guardada (snapshot de la constancia o configuración del
         banco) que no esté vacía y no apunte a localhost / 127.0.0.1.
      3. request.build_absolute_uri('/') (el host con el que se abrió la página).
    """
    url_env = os.environ.get('URL_BASE_VERIFICACION', '').strip()
    if url_env:
        return url_env.rstrip('/')
    for url in urls_guardadas:
        url = (url or '').strip()
        if url and not _es_url_local(url):
            return url.rstrip('/')
    return request.build_absolute_uri('/').rstrip('/')


def construir_url_verificacion(base_url, folio, codigo):
    query = urlencode({'folio': folio, 'codigo': codigo})
    return f"{base_url.rstrip('/')}/verificar-constancia/?{query}"


def obtener_config_banco():
    cfg = ConfiguracionBanco.objects.first()
    if not cfg:
        cfg = ConfiguracionBanco.objects.create()
    return cfg


def calcular_resumen_registros(qs):
    peso_alimentos = 0.0
    peso_no_alimentos = 0.0
    co2_total = 0.0
    desglose_map = {}

    for r in qs.select_related('categoria_banco', 'categoria_banco__factor_emision', 'donante'):
        peso = float(r.peso_kg)
        cat = r.categoria_banco
        if cat.es_alimento:
            peso_alimentos += peso
            factor = float(cat.factor_emision.factor_kg_co2_por_kg)
            co2 = peso * factor
            co2_total += co2
            key = cat.nombre
            if key not in desglose_map:
                desglose_map[key] = {
                    'categoria_banco': cat.nombre,
                    'grupo_emision': cat.factor_emision.categoria,
                    'peso_kg': 0.0,
                    'peso_ton': 0.0,
                    'factor': factor,
                    'co2_kg': 0.0,
                    'fuente': cat.factor_emision.fuente,
                    'vigencia': cat.factor_emision.vigencia,
                }
            desglose_map[key]['peso_kg'] += peso
            desglose_map[key]['peso_ton'] = desglose_map[key]['peso_kg'] / 1000.0
            desglose_map[key]['co2_kg'] += co2
        else:
            peso_no_alimentos += peso

    desglose = sorted(desglose_map.values(), key=lambda x: x['peso_kg'], reverse=True)
    return {
        'total_lotes': qs.count(),
        'peso_alimentos_kg': peso_alimentos,
        'peso_alimentos_ton': peso_alimentos / 1000.0,
        'peso_no_alimentos_kg': peso_no_alimentos,
        'peso_no_alimentos_ton': peso_no_alimentos / 1000.0,
        'co2_evitado_kg': co2_total,
        'co2_evitado_ton': co2_total / 1000.0,
        'raciones_estimadas': int(round(peso_alimentos / 0.4)) if peso_alimentos else 0,
        'arboles_equivalentes': int(round(co2_total / 21.0)) if co2_total else 0,
        'km_auto_equivalentes': int(round(co2_total / 0.192)) if co2_total else 0,
        'desglose': desglose,
    }


def _normalizar_header(val):
    if val is None:
        return ''
    return re.sub(r'\s+', ' ', str(val).strip().upper())


def _parsear_fecha(val, fecha_anterior, anio_default):
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    if val is None or str(val).strip() == '':
        return fecha_anterior
    txt = str(val).strip()
    m = re.match(r'^(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?$', txt)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        anio = int(y) + 2000 if (y and len(y) == 2) else (int(y) if y else anio_default)
        try:
            return datetime.date(anio, mo, d)
        except ValueError:
            return fecha_anterior
    return fecha_anterior


def importar_excel_bamx(archivo_subido, usuario):
    contenido = archivo_subido.read()
    hash_sha256 = hashlib.sha256(contenido).hexdigest()

    duplicado = LoteImportacion.objects.filter(hash_sha256=hash_sha256, estado='ACTIVO').first()
    if duplicado:
        return None, f"Este archivo exacto ya fue importado y está ACTIVO (subido el {duplicado.fecha_importacion.strftime('%d/%m/%Y %H:%M')} por {duplicado.usuario.username})."

    wb = openpyxl.load_workbook(io.BytesIO(contenido), data_only=True)
    hoja_nombre = 'ENTRADAS' if 'ENTRADAS' in wb.sheetnames else wb.sheetnames[0]
    ws = wb[hoja_nombre]

    categorias_db = {_normalizar_header(c.nombre): c for c in CategoriaBanco.objects.select_related('factor_emision')}

    header_row_idx = None
    col_map = {}
    col_fecha = None
    col_donante = None

    for idx, row in enumerate(ws.iter_rows(min_row=1, max_row=15, values_only=True), start=1):
        norm_row = [_normalizar_header(c) for c in row]
        matches = {}
        for col_i, h in enumerate(norm_row):
            if h in categorias_db:
                matches[col_i] = categorias_db[h]
        if len(matches) >= 3:
            header_row_idx = idx
            col_map = matches
            for col_i, h in enumerate(norm_row):
                if h in ('FECHA', 'DIA', 'DÍA'):
                    col_fecha = col_i
                elif h in ('DONANTE', 'PROVEEDOR', 'CONCEPTO', 'EMPRESA', 'PROCEDENCIA'):
                    col_donante = col_i
            if col_fecha is None:
                col_fecha = 0
            if col_donante is None:
                col_donante = 1 if col_fecha == 0 else 0
            break

    if not header_row_idx:
        return None, "No se encontraron encabezados de categorías BAMX válidas en el archivo Excel."

    anio_actual = timezone.localdate().year
    fecha_actual = timezone.localdate()
    lote = LoteImportacion.objects.create(
        archivo_nombre=archivo_subido.name,
        hash_sha256=hash_sha256,
        hoja=hoja_nombre,
        usuario=usuario,
        estado='ACTIVO',
    )

    creados = 0
    actualizados = 0
    total_kg = Decimal('0')
    total_co2 = Decimal('0')
    secuencias = {}
    fechas_vistas = []

    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        donante_raw = row[col_donante] if col_donante < len(row) else None
        donante_txt = _normalizar_header(donante_raw)
        if not donante_txt or any(k in donante_txt for k in ('SALDO INICIAL', 'TOTAL INGRESO', 'TOTAL GENERAL', 'SUMA')):
            continue

        fecha_val = row[col_fecha] if col_fecha < len(row) else None
        fecha_actual = _parsear_fecha(fecha_val, fecha_actual, anio_actual)
        fechas_vistas.append(fecha_actual)

        donante_obj, _ = Donante.objects.get_or_create(nombre=donante_txt)

        for col_i, cat_obj in col_map.items():
            if col_i >= len(row):
                continue
            val = row[col_i]
            if val is None or val == '':
                continue
            try:
                peso = Decimal(str(val).replace(',', '').strip())
            except Exception:
                continue
            if peso <= 0:
                continue

            key_base = f"{fecha_actual.isoformat()}|{donante_txt}|{cat_obj.nombre}"
            secuencias[key_base] = secuencias.get(key_base, 0) + 1
            clave_unica = f"{key_base}|{secuencias[key_base]}"

            obj, created = RegistroAlimento.objects.update_or_create(
                clave_unica=clave_unica,
                defaults={
                    'fecha': fecha_actual,
                    'donante': donante_obj,
                    'categoria_banco': cat_obj,
                    'peso_kg': peso,
                    'origen': 'EXCEL',
                    'lote_importacion': lote,
                    'usuario': usuario,
                    'estado': 'ACTIVO',
                    'cancelado_por': None,
                    'fecha_cancelacion': None,
                    'motivo_cancelacion': '',
                }
            )
            if created:
                creados += 1
            else:
                actualizados += 1
            total_kg += peso
            if cat_obj.es_alimento:
                total_co2 += peso * cat_obj.factor_emision.factor_kg_co2_por_kg

    if fechas_vistas:
        lote.periodo_texto = f"{min(fechas_vistas).strftime('%d/%m/%Y')} - {max(fechas_vistas).strftime('%d/%m/%Y')}"
    lote.registros_creados = creados
    lote.registros_actualizados = actualizados
    lote.total_kg = total_kg
    lote.total_co2_kg = total_co2
    lote.save()

    return lote, None