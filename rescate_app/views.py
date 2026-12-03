import csv
import hashlib
import hmac
import json
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import (
    BitacoraAuditoria, CategoriaBanco, ConfiguracionBanco, ConstanciaDonacion,
    Donante, FactorEmision, LoteImportacion, RegistroAlimento, TrazabilidadLoteFSSC
)
from .utils import (
    calcular_resumen_registros, construir_url_verificacion, generar_qr_base64,
    importar_excel_bamx, obtener_config_banco, obtener_ip,
    obtener_url_base_verificacion, registrar_auditoria
)


def login_view(request):
    if request.user.is_authenticated:
        return redirect('registro_lotes')
    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active:
            login(request, user)
            registrar_auditoria(request, 'INICIO_SESION', 'Autenticación', f'Acceso exitoso del usuario {user.username}.', user_override=user)
            return redirect('registro_lotes')
        error = 'Credenciales inválidas o cuenta inactiva.'
    return render(request, 'login.html', {'error': error})


@login_required
def logout_view(request):
    registrar_auditoria(request, 'CIERRE_SESION', 'Autenticación', f'Cierre de sesión del usuario {request.user.username}.')
    logout(request)
    return redirect('login')


@login_required
def registro_lotes(request):
    tab_activa = request.GET.get('tab', 'manual')
    resumen_importacion = None
    error_importacion = None

    if request.method == 'POST':
        accion = request.POST.get('accion', 'manual')
        if accion == 'excel':
            tab_activa = 'excel'
            archivo = request.FILES.get('archivo_excel')
            if not archivo or not archivo.name.lower().endswith('.xlsx'):
                error_importacion = 'Selecciona un archivo válido con extensión .xlsx.'
            else:
                lote, err = importar_excel_bamx(archivo, request.user)
                if err:
                    error_importacion = err
                else:
                    resumen_importacion = lote
                    registrar_auditoria(
                        request, 'IMPORTAR_EXCEL', 'Registro de Lotes',
                        f'Importación "{lote.archivo_nombre}" ({lote.registros_creados} creados, {lote.registros_actualizados} actualizados, {lote.total_kg} kg).'
                    )
        else:
            donante_nombre = request.POST.get('donante', '').strip().upper()
            cat_id = request.POST.get('categoria_banco')
            peso_str = request.POST.get('peso_kg', '0')
            fecha_str = request.POST.get('fecha') or timezone.localdate().isoformat()
            etiqueta = request.POST.get('etiqueta', '').strip()

            if donante_nombre and cat_id and Decimal(peso_str) > 0:
                donante_obj, _ = Donante.objects.get_or_create(nombre=donante_nombre)
                cat_obj = get_object_or_404(CategoriaBanco, pk=cat_id)
                reg = RegistroAlimento.objects.create(
                    fecha=fecha_str,
                    donante=donante_obj,
                    categoria_banco=cat_obj,
                    peso_kg=Decimal(peso_str),
                    etiqueta=etiqueta,
                    origen='MANUAL',
                    usuario=request.user,
                    estado='ACTIVO',
                )
                registrar_auditoria(
                    request, 'CAPTURA_MANUAL', 'Registro de Lotes',
                    f'Registro #{reg.id}: {donante_obj.nombre} | {cat_obj.nombre} | {reg.peso_kg} kg ({reg.fecha}).'
                )
                if request.headers.get('HX-Request'):
                    return render(request, 'partials/fila_registro.html', {'registro': reg})
                messages.success(request, 'Lote registrado correctamente.')
                return redirect('registro_lotes')

    donante_q = request.GET.get('donante', '').strip()
    estado_q = request.GET.get('estado', 'ACTIVO')
    qs = RegistroAlimento.objects.select_related('donante', 'categoria_banco', 'categoria_banco__factor_emision', 'usuario', 'cancelado_por')
    if estado_q in ('ACTIVO', 'CANCELADO'):
        qs = qs.filter(estado=estado_q)
    if donante_q:
        qs = qs.filter(donante__nombre__icontains=donante_q)

    context = {
        'registros': qs[:200],
        'total_registros': qs.count(),
        'categorias': CategoriaBanco.objects.select_related('factor_emision').all(),
        'donantes': Donante.objects.all(),
        'importaciones': LoteImportacion.objects.select_related('usuario', 'cancelado_por').all(),
        'hoy': timezone.localdate().isoformat(),
        'tab_activa': tab_activa,
        'resumen_importacion': resumen_importacion,
        'error_importacion': error_importacion,
        'donante_q': donante_q,
        'estado_q': estado_q,
    }
    return render(request, 'registro.html', context)


@login_required
def cancelar_registro(request, pk):
    if not request.user.is_staff:
        return HttpResponse('Solo el Administrador puede cancelar registros.', status=403)
    reg = get_object_or_404(RegistroAlimento, pk=pk)
    if request.method == 'POST':
        motivo = request.POST.get('motivo', '').strip()
        if not motivo:
            messages.error(request, 'Es obligatorio escribir una justificación para cancelar un registro.')
            return redirect('registro_lotes')
        reg.estado = 'CANCELADO'
        reg.cancelado_por = request.user
        reg.fecha_cancelacion = timezone.now()
        reg.motivo_cancelacion = motivo
        reg.clave_unica = None
        reg.save()
        registrar_auditoria(
            request, 'CANCELAR_REGISTRO', 'Registro de Lotes',
            f'Registro #{reg.id} ({reg.donante.nombre}, {reg.peso_kg} kg) cancelado. Justificación: {motivo}'
        )
        messages.success(request, f'Registro #{reg.id} cancelado con justificación registrada en auditoría.')
    return redirect('registro_lotes')


@login_required
def cancelar_importacion(request, pk):
    if not request.user.is_staff:
        return HttpResponse('Solo el Administrador puede cancelar importaciones.', status=403)
    lote = get_object_or_404(LoteImportacion, pk=pk)
    if request.method == 'POST':
        motivo = request.POST.get('motivo', '').strip()
        if not motivo:
            messages.error(request, 'Debes indicar una justificación para cancelar la importación.')
            return redirect('/?tab=excel')
        ahora = timezone.now()
        lote.estado = 'CANCELADO'
        lote.cancelado_por = request.user
        lote.fecha_cancelacion = ahora
        lote.motivo_cancelacion = motivo
        lote.save()

        regs = lote.registros.filter(estado='ACTIVO')
        cantidad = regs.count()
        for r in regs:
            r.estado = 'CANCELADO'
            r.cancelado_por = request.user
            r.fecha_cancelacion = ahora
            r.motivo_cancelacion = f'Importación cancelada: {motivo}'
            r.clave_unica = None
            r.save()

        registrar_auditoria(
            request, 'CANCELAR_IMPORTACION', 'Registro de Lotes',
            f'Importación "{lote.archivo_nombre}" ({cantidad} registros) cancelada. Justificación: {motivo}'
        )
        messages.success(request, f'Importación "{lote.archivo_nombre}" cancelada ({cantidad} registros desactivados).')
    return redirect('/?tab=excel')


@login_required
def motor_calculo(request):
    desde = request.GET.get('desde', '')
    hasta = request.GET.get('hasta', '')
    qs = RegistroAlimento.objects.filter(estado='ACTIVO')
    if desde:
        qs = qs.filter(fecha__gte=desde)
    if hasta:
        qs = qs.filter(fecha__lte=hasta)

    resumen = calcular_resumen_registros(qs)
    labels = [d['categoria_banco'] for d in resumen['desglose']]
    pesos = [round(d['peso_kg'], 2) for d in resumen['desglose']]
    co2s = [round(d['co2_kg'], 2) for d in resumen['desglose']]

    context = {
        'resumen': resumen,
        'desde': desde,
        'hasta': hasta,
        'labels_json': json.dumps(labels),
        'pesos_json': json.dumps(pesos),
        'co2s_json': json.dumps(co2s),
        'factores': FactorEmision.objects.all(),
    }
    return render(request, 'motor_calculo.html', context)


@login_required
def constancias_panel(request):
    donante_id = request.GET.get('donante', '')
    desde = request.GET.get('desde', '')
    hasta = request.GET.get('hasta', '')
    tipo = request.GET.get('tipo', 'UNIVERSAL')

    donante_sel = Donante.objects.filter(pk=donante_id).first() if donante_id else None
    preview = None
    if donante_sel:
        qs = RegistroAlimento.objects.filter(estado='ACTIVO', donante=donante_sel)
        if desde:
            qs = qs.filter(fecha__gte=desde)
        if hasta:
            qs = qs.filter(fecha__lte=hasta)
        resumen = calcular_resumen_registros(qs)
        fechas = list(qs.values_list('fecha', flat=True))
        preview = {
            **resumen,
            'periodo_desde': min(fechas) if fechas else None,
            'periodo_hasta': max(fechas) if fechas else None,
        }

    context = {
        'config_banco': obtener_config_banco(),
        'donantes': Donante.objects.all(),
        'donante_sel': donante_sel,
        'desde': desde,
        'hasta': hasta,
        'tipo': tipo,
        'preview': preview,
        'constancias': ConstanciaDonacion.objects.select_related('donante', 'emitida_por', 'cancelada_por').all(),
    }
    return render(request, 'constancias.html', context)


@login_required
def emitir_constancia(request):
    if request.method != 'POST':
        return redirect('constancias')

    donante = get_object_or_404(Donante, pk=request.POST.get('donante_id'))
    tipo = request.POST.get('tipo', 'UNIVERSAL')
    if tipo not in ('UNIVERSAL', 'FSSC_22000'):
        tipo = 'UNIVERSAL'

    desde = request.POST.get('desde', '')
    hasta = request.POST.get('hasta', '')

    qs = RegistroAlimento.objects.filter(estado='ACTIVO', donante=donante)
    if desde:
        qs = qs.filter(fecha__gte=desde)
    if hasta:
        qs = qs.filter(fecha__lte=hasta)

    if not qs.exists() and tipo == 'UNIVERSAL':
        messages.error(request, 'No hay registros activos para ese donante en el periodo seleccionado.')
        return redirect('constancias')

    resumen = calcular_resumen_registros(qs)
    fechas = list(qs.values_list('fecha', flat=True))
    p_desde = min(fechas) if fechas else (desde or None)
    p_hasta = max(fechas) if fechas else (hasta or None)

    anio = timezone.localdate().year
    prefijo = 'BAMX-FSSC' if tipo == 'FSSC_22000' else 'BAMX-UNI'
    consecutivo = ConstanciaDonacion.objects.filter(tipo=tipo).count() + 1
    folio = f"{prefijo}-{anio}-{consecutivo:04d}"
    while ConstanciaDonacion.objects.filter(folio=folio).exists():
        consecutivo += 1
        folio = f"{prefijo}-{anio}-{consecutivo:04d}"

    raw_hash = f"{folio}|{donante.id}|{resumen['peso_alimentos_kg']:.3f}|{timezone.now().isoformat()}"
    codigo = hashlib.sha256(raw_hash.encode('utf-8')).hexdigest()[:12].upper()

    cfg = obtener_config_banco()
    snapshot_banco = {
        'nombre_comercial': cfg.nombre_comercial,
        'razon_social': cfg.razon_social,
        'rfc': cfg.rfc,
        'domicilio_fiscal': cfg.domicilio_fiscal,
        'donataria_autorizada': cfg.donataria_autorizada,
        'firmante_nombre': cfg.firmante_nombre,
        'firmante_cargo': cfg.firmante_cargo,
        # Se guarda la URL efectiva (nunca localhost si hay alternativa); el QR
        # se vuelve a calcular al mostrar la constancia en ver_constancia.
        'url_base_verificacion': obtener_url_base_verificacion(request, cfg.url_base_verificacion),
    }
    snapshot_donante = {
        'nombre': donante.nombre,
        'razon_social': donante.razon_social,
        'rfc': donante.rfc,
    }

    constancia = ConstanciaDonacion.objects.create(
        folio=folio,
        codigo_verificacion=codigo,
        tipo=tipo,
        donante=donante,
        periodo_desde=p_desde,
        periodo_hasta=p_hasta,
        total_lotes=resumen['total_lotes'],
        peso_alimentos_kg=Decimal(str(round(resumen['peso_alimentos_kg'], 3))),
        peso_no_alimentos_kg=Decimal(str(round(resumen['peso_no_alimentos_kg'], 3))),
        co2_evitado_kg=Decimal(str(round(resumen['co2_evitado_kg'], 3))),
        desglose_json=resumen['desglose'],
        snapshot_banco=snapshot_banco,
        snapshot_donante=snapshot_donante,
        emitida_por=request.user,
        estado='VIGENTE',
    )

    if tipo == 'FSSC_22000':
        lotes_num = request.POST.getlist('fssc_lote[]')
        lotes_desc = request.POST.getlist('fssc_producto[]')
        lotes_cad = request.POST.getlist('fssc_caducidad[]')
        lotes_peso = request.POST.getlist('fssc_peso[]')
        lotes_ver = request.POST.getlist('fssc_verificado[]')
        lotes_obs = request.POST.getlist('fssc_obs[]')

        for i in range(len(lotes_num)):
            num = lotes_num[i].strip()
            prod = lotes_desc[i].strip() if i < len(lotes_desc) else ''
            if not num and not prod:
                continue
            cad = lotes_cad[i].strip() if i < len(lotes_cad) and lotes_cad[i].strip() else None
            try:
                peso_l = Decimal(lotes_peso[i].strip()) if i < len(lotes_peso) and lotes_peso[i].strip() else Decimal('0')
            except Exception:
                peso_l = Decimal('0')
            verif = (str(i) in lotes_ver) or ('on' in lotes_ver)
            obs = lotes_obs[i].strip() if i < len(lotes_obs) else ''
            TrazabilidadLoteFSSC.objects.create(
                constancia=constancia,
                numero_lote_donante=num or 'N/A',
                descripcion_producto=prod or 'Producto donado',
                fecha_caducidad=cad,
                peso_kg=peso_l,
                verificado_por_banco=verif,
                observaciones=obs,
            )

    registrar_auditoria(
        request, 'EMITIR_CONSTANCIA', 'Constancias',
        f'Constancia {constancia.folio} ({constancia.get_tipo_display()}) emitida para {donante.nombre} ({constancia.peso_alimentos_ton:.4f} t).'
    )
    return redirect('ver_constancia', pk=constancia.pk)


@login_required
def ver_constancia(request, pk):
    constancia = get_object_or_404(ConstanciaDonacion.objects.select_related('donante', 'emitida_por', 'cancelada_por'), pk=pk)
    # El QR se calcula al mostrar: las constancias emitidas con localhost en el
    # snapshot obtienen una URL válida sin necesidad de reemitirlas.
    base_url = obtener_url_base_verificacion(
        request,
        constancia.snapshot_banco.get('url_base_verificacion'),
        obtener_config_banco().url_base_verificacion,
    )
    verify_url = construir_url_verificacion(base_url, constancia.folio, constancia.codigo_verificacion)
    qr_data_uri = generar_qr_base64(verify_url)
    raciones = int(round(float(constancia.peso_alimentos_kg) / 0.4)) if constancia.peso_alimentos_kg else 0
    arboles = int(round(float(constancia.co2_evitado_kg) / 21.0)) if constancia.co2_evitado_kg else 0
    km_auto = int(round(float(constancia.co2_evitado_kg) / 0.192)) if constancia.co2_evitado_kg else 0
    # La constancia conserva su snapshot de factores: solo las calculadas con el
    # catálogo EPA WARM v16 muestran la nota de esa metodología.
    factores_warm = any('WARM v16' in (d.get('fuente') or '') for d in (constancia.desglose_json or []))

    return render(request, 'ver_constancia.html', {
        'c': constancia,
        'qr_data_uri': qr_data_uri,
        'verify_url': verify_url,
        'raciones': raciones,
        'arboles': arboles,
        'km_auto': km_auto,
        'factores_warm': factores_warm,
        'lotes_fssc': constancia.lotes_fssc.all(),
    })


@login_required
def cancelar_constancia(request, pk):
    if not request.user.is_staff:
        return HttpResponse('Solo el Administrador puede cancelar constancias.', status=403)
    constancia = get_object_or_404(ConstanciaDonacion, pk=pk)
    if request.method == 'POST':
        motivo = request.POST.get('motivo', '').strip()
        if not motivo:
            messages.error(request, 'Debes proporcionar una justificación para cancelar la constancia.')
            return redirect('constancias')
        constancia.estado = 'CANCELADA'
        constancia.cancelada_por = request.user
        constancia.fecha_cancelacion = timezone.now()
        constancia.motivo_cancelacion = motivo
        constancia.save()
        registrar_auditoria(
            request, 'CANCELAR_CONSTANCIA', 'Constancias',
            f'Constancia {constancia.folio} ({constancia.donante.nombre}) cancelada. Justificación: {motivo}'
        )
        messages.success(request, f'Constancia {constancia.folio} cancelada y registrada en auditoría.')
    return redirect('constancias')


@login_required
def exportar_csv(request):
    donante_id = request.GET.get('donante', '')
    desde = request.GET.get('desde', '')
    hasta = request.GET.get('hasta', '')
    qs = RegistroAlimento.objects.filter(estado='ACTIVO').select_related('donante', 'categoria_banco', 'categoria_banco__factor_emision')
    if donante_id:
        qs = qs.filter(donante_id=donante_id)
    if desde:
        qs = qs.filter(fecha__gte=desde)
    if hasta:
        qs = qs.filter(fecha__lte=hasta)

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="respaldo_donaciones_bamx.csv"'
    response.write('\ufeff')
    writer = csv.writer(response)
    writer.writerow(['Fecha', 'Donante', 'Categoría', 'Es Alimento', 'Peso (kg)', 'Peso (t)', 'Factor (kg CO2e/kg)', 'CO2e Evitado (kg)', 'Origen'])
    for r in qs:
        writer.writerow([
            r.fecha.isoformat(),
            r.donante.nombre,
            r.categoria_banco.nombre,
            'Sí' if r.categoria_banco.es_alimento else 'No',
            f"{r.peso_kg:.3f}",
            f"{r.peso_ton:.6f}",
            f"{r.categoria_banco.factor_emision.factor_kg_co2_por_kg:.4f}" if r.categoria_banco.es_alimento else '0.0000',
            f"{r.co2_evitado:.3f}",
            r.get_origen_display(),
        ])
    registrar_auditoria(request, 'EXPORTAR_CSV', 'Constancias', f'Exportación de respaldo CSV ({qs.count()} registros).')
    return response


@login_required
def configurar_banco(request):
    if not request.user.is_staff:
        return HttpResponse(status=403)
    if request.method == 'POST':
        cfg = obtener_config_banco()
        cfg.nombre_comercial = request.POST.get('nombre_comercial', cfg.nombre_comercial).strip()
        cfg.razon_social = request.POST.get('razon_social', '').strip()
        cfg.rfc = request.POST.get('rfc', '').strip().upper()
        cfg.domicilio_fiscal = request.POST.get('domicilio_fiscal', '').strip()
        cfg.donataria_autorizada = request.POST.get('donataria_autorizada', '').strip()
        cfg.firmante_nombre = request.POST.get('firmante_nombre', '').strip()
        cfg.firmante_cargo = request.POST.get('firmante_cargo', '').strip()
        cfg.url_base_verificacion = request.POST.get('url_base_verificacion', 'http://localhost').strip()
        cfg.save()
        registrar_auditoria(request, 'ACTUALIZAR_DATOS_BANCO', 'Constancias', f'Datos fiscales del banco actualizados ({cfg.razon_social} / {cfg.rfc}).')
        messages.success(request, 'Datos institucionales del Banco actualizados.')
    return redirect('constancias')


@login_required
def configurar_donante(request):
    if not request.user.is_staff:
        return HttpResponse(status=403)
    if request.method == 'POST':
        donante = get_object_or_404(Donante, pk=request.POST.get('donante_id'))
        donante.razon_social = request.POST.get('razon_social', '').strip()
        donante.rfc = request.POST.get('rfc', '').strip().upper()
        donante.contacto = request.POST.get('contacto', '').strip()
        donante.save()
        registrar_auditoria(request, 'ACTUALIZAR_DONANTE', 'Constancias', f'Datos fiscales de {donante.nombre} actualizados ({donante.rfc}).')
        messages.success(request, f'Datos fiscales de {donante.nombre} actualizados.')
    return redirect('constancias')


VERIFICACION_MAX_INTENTOS = 20
VERIFICACION_VENTANA_SEG = 10 * 60
MENSAJE_VERIFICACION_FALLIDA = 'No se pudo verificar la constancia con los datos proporcionados'


def _excede_limite_verificacion(request):
    """Cuenta intentos por IP en el caché de Django (ventana fija de 10 min).

    Nota: sin CACHES configurado, Django usa LocMemCache, que vive en la memoria
    de cada proceso. Con varios workers de gunicorn cada uno lleva su propio
    contador y se reinicia al reiniciar el proceso; para un límite global se
    necesitaría un caché compartido (Redis, base de datos, etc.).
    """
    clave = f"verificar-constancia:{obtener_ip(request) or 'sin-ip'}"
    cache.add(clave, 0, VERIFICACION_VENTANA_SEG)
    try:
        intentos = cache.incr(clave)
    except ValueError:
        # La clave expiró entre add() e incr(): se inicia una ventana nueva.
        cache.set(clave, 1, VERIFICACION_VENTANA_SEG)
        intentos = 1
    return intentos > VERIFICACION_MAX_INTENTOS


def verificar_constancia(request):
    folio = request.GET.get('folio', '').strip().upper()
    codigo = ''.join(request.GET.get('codigo', '').split()).upper()
    constancia = None
    buscado = bool(folio or codigo)
    error = None

    if buscado:
        if _excede_limite_verificacion(request):
            return render(request, 'verificar_constancia.html', {
                'folio': folio,
                'codigo': codigo,
                'buscado': False,
                'error': 'Demasiados intentos de verificación. Espera unos minutos e inténtalo de nuevo.',
            }, status=429)

        if not folio or not codigo:
            error = 'Ingresa el folio y el código de verificación de la constancia.'
        else:
            candidata = ConstanciaDonacion.objects.filter(folio=folio).first()
            codigo_real = (candidata.codigo_verificacion if candidata else '').upper()
            # compare_digest evita distinguir por tiempo de respuesta.
            if candidata and hmac.compare_digest(codigo_real, codigo):
                constancia = candidata
            else:
                error = MENSAJE_VERIFICACION_FALLIDA

    return render(request, 'verificar_constancia.html', {
        'folio': folio,
        'codigo': codigo,
        'constancia': constancia,
        'buscado': buscado,
        'error': error,
    })


@login_required
def bitacora_auditoria(request):
    usuario_q = request.GET.get('usuario', '').strip()
    modulo_q = request.GET.get('modulo', '').strip()
    qs = BitacoraAuditoria.objects.all()
    if usuario_q:
        qs = qs.filter(username_snapshot__icontains=usuario_q)
    if modulo_q:
        qs = qs.filter(modulo=modulo_q)

    modulos = BitacoraAuditoria.objects.values_list('modulo', flat=True).distinct().order_by('modulo')
    return render(request, 'auditoria.html', {
        'eventos': qs[:300],
        'total_eventos': qs.count(),
        'usuario_q': usuario_q,
        'modulo_q': modulo_q,
        'modulos': modulos,
    })


@login_required
def gestionar_cuentas(request):
    if not request.user.is_staff:
        return redirect('registro_lotes')
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        rol = request.POST.get('rol', 'capturista')
        if not username or not password:
            messages.error(request, 'Usuario y contraseña obligatorios.')
        elif User.objects.filter(username=username).exists():
            messages.error(request, 'Ese nombre de usuario ya existe.')
        else:
            u = User.objects.create_user(username=username, email=email, password=password)
            u.is_staff = (rol == 'admin')
            u.save()
            registrar_auditoria(request, 'CREAR_CUENTA', 'Cuentas de Acceso', f'Cuenta creada: {u.username} (Rol: {"Administrador" if u.is_staff else "Capturista"}).')
            messages.success(request, f'Cuenta "{u.username}" creada correctamente.')
        return redirect('cuentas')

    return render(request, 'cuentas.html', {'usuarios': User.objects.all().order_by('-is_staff', 'username')})


@login_required
def editar_cuenta(request, pk):
    if not request.user.is_staff:
        return redirect('registro_lotes')
    u = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        nuevo_user = request.POST.get('username', '').strip()
        nuevo_email = request.POST.get('email', '').strip()
        nuevo_rol = request.POST.get('rol', 'capturista')
        activo = request.POST.get('is_active') == '1'
        nueva_pass = request.POST.get('password', '').strip()

        if u.pk == request.user.pk and (not activo or nuevo_rol != 'admin'):
            messages.error(request, 'No puedes desactivar tu propia cuenta ni quitarte el rol de Administrador.')
            return redirect('cuentas')

        if nuevo_user and nuevo_user != u.username:
            if User.objects.filter(username=nuevo_user).exclude(pk=u.pk).exists():
                messages.error(request, 'Ese nombre de usuario ya está en uso.')
                return redirect('cuentas')
            u.username = nuevo_user
        u.email = nuevo_email
        u.is_staff = (nuevo_rol == 'admin')
        u.is_active = activo
        if nueva_pass:
            u.set_password(nueva_pass)
        u.save()
        registrar_auditoria(
            request, 'EDITAR_CUENTA', 'Cuentas de Acceso',
            f'Cuenta modificada: {u.username} (Rol: {"Administrador" if u.is_staff else "Capturista"}, Activo: {u.is_active}).'
        )
        messages.success(request, f'Cuenta "{u.username}" actualizada.')
    return redirect('cuentas')