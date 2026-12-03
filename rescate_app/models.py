from decimal import Decimal
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class ConfiguracionBanco(models.Model):
    nombre_comercial = models.CharField(max_length=200, default='Banco de Alimentos de Veracruz')
    razon_social = models.CharField(max_length=255, blank=True, default='')
    rfc = models.CharField(max_length=20, blank=True, default='')
    domicilio_fiscal = models.CharField(max_length=300, blank=True, default='')
    donataria_autorizada = models.CharField(max_length=150, blank=True, default='')
    firmante_nombre = models.CharField(max_length=150, blank=True, default='')
    firmante_cargo = models.CharField(max_length=150, default='Dirección Operativa')
    url_base_verificacion = models.CharField(max_length=255, default='http://localhost')

    def __str__(self):
        return self.nombre_comercial


class Donante(models.Model):
    nombre = models.CharField(max_length=200, unique=True)
    razon_social = models.CharField(max_length=255, blank=True, default='')
    rfc = models.CharField(max_length=20, blank=True, default='')
    contacto = models.CharField(max_length=150, blank=True, default='')
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class FactorEmision(models.Model):
    categoria = models.CharField(max_length=100, unique=True)
    # 4 decimales: los factores EPA WARM v16 convertidos a kg CO2e/kg (p. ej. 0.5953).
    factor_kg_co2_por_kg = models.DecimalField(max_digits=8, decimal_places=4)
    fuente = models.CharField(max_length=180, blank=True, default='')
    vigencia = models.CharField(max_length=30, default='2026')

    class Meta:
        ordering = ['categoria']

    def __str__(self):
        return f"{self.categoria} ({self.factor_kg_co2_por_kg} kg CO2e/kg)"


class CategoriaBanco(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    factor_emision = models.ForeignKey(FactorEmision, on_delete=models.PROTECT, related_name='categorias_banco')
    es_alimento = models.BooleanField(default=True)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class LoteImportacion(models.Model):
    ESTADOS = [('ACTIVO', 'Activo'), ('CANCELADO', 'Cancelado')]
    archivo_nombre = models.CharField(max_length=255)
    hash_sha256 = models.CharField(max_length=64, db_index=True)
    hoja = models.CharField(max_length=100, default='ENTRADAS')
    periodo_texto = models.CharField(max_length=100, blank=True, default='')
    usuario = models.ForeignKey(User, on_delete=models.PROTECT, related_name='importaciones')
    fecha_importacion = models.DateTimeField(auto_now_add=True)
    registros_creados = models.IntegerField(default=0)
    registros_actualizados = models.IntegerField(default=0)
    total_kg = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal('0'))
    total_co2_kg = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal('0'))
    estado = models.CharField(max_length=20, choices=ESTADOS, default='ACTIVO')
    cancelado_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name='importaciones_canceladas')
    fecha_cancelacion = models.DateTimeField(null=True, blank=True)
    motivo_cancelacion = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-fecha_importacion']

    def __str__(self):
        return f"{self.archivo_nombre} ({self.estado})"


class RegistroAlimento(models.Model):
    ORIGENES = [('MANUAL', 'Captura Manual'), ('EXCEL', 'Importación Excel')]
    ESTADOS = [('ACTIVO', 'Activo'), ('CANCELADO', 'Cancelado')]

    fecha = models.DateField(default=timezone.localdate)
    donante = models.ForeignKey(Donante, on_delete=models.PROTECT, related_name='registros')
    categoria_banco = models.ForeignKey(CategoriaBanco, on_delete=models.PROTECT, related_name='registros')
    peso_kg = models.DecimalField(max_digits=12, decimal_places=3)
    etiqueta = models.CharField(max_length=255, blank=True, default='')
    origen = models.CharField(max_length=20, choices=ORIGENES, default='MANUAL')
    clave_unica = models.CharField(max_length=255, unique=True, null=True, blank=True)
    lote_importacion = models.ForeignKey(LoteImportacion, null=True, blank=True, on_delete=models.PROTECT, related_name='registros')
    usuario = models.ForeignKey(User, on_delete=models.PROTECT, related_name='registros_creados')
    creado_en = models.DateTimeField(auto_now_add=True)

    estado = models.CharField(max_length=20, choices=ESTADOS, default='ACTIVO')
    cancelado_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name='registros_cancelados')
    fecha_cancelacion = models.DateTimeField(null=True, blank=True)
    motivo_cancelacion = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-fecha', '-id']

    @property
    def peso_ton(self):
        return float(self.peso_kg) / 1000.0

    @property
    def co2_evitado(self):
        if not self.categoria_banco.es_alimento:
            return 0.0
        return float(self.peso_kg) * float(self.categoria_banco.factor_emision.factor_kg_co2_por_kg)


class ConstanciaDonacion(models.Model):
    TIPOS = [
        ('UNIVERSAL', 'Universal (ISO 14001 · NIS B-1 · GRI 306)'),
        ('FSSC_22000', 'Extendida — Lista de Trazabilidad FSSC 22000 (Cláusula 2.5.16)'),
    ]
    ESTADOS = [('VIGENTE', 'Vigente'), ('CANCELADA', 'Cancelada')]

    folio = models.CharField(max_length=60, unique=True)
    codigo_verificacion = models.CharField(max_length=20, db_index=True)
    tipo = models.CharField(max_length=20, choices=TIPOS, default='UNIVERSAL')
    donante = models.ForeignKey(Donante, on_delete=models.PROTECT, related_name='constancias')
    periodo_desde = models.DateField(null=True, blank=True)
    periodo_hasta = models.DateField(null=True, blank=True)
    total_lotes = models.IntegerField(default=0)
    peso_alimentos_kg = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal('0'))
    peso_no_alimentos_kg = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal('0'))
    co2_evitado_kg = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal('0'))
    desglose_json = models.JSONField(default=list)
    declaracion_destino = models.TextField(
        default='Los productos anteriores fueron recibidos para consumo humano, desviados del relleno sanitario/eliminación.'
    )
    snapshot_banco = models.JSONField(default=dict)
    snapshot_donante = models.JSONField(default=dict)
    emitida_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name='constancias_emitidas')
    fecha_emision = models.DateTimeField(auto_now_add=True)

    estado = models.CharField(max_length=20, choices=ESTADOS, default='VIGENTE')
    cancelada_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name='constancias_canceladas')
    fecha_cancelacion = models.DateTimeField(null=True, blank=True)
    motivo_cancelacion = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-fecha_emision']

    @property
    def peso_alimentos_ton(self):
        return float(self.peso_alimentos_kg) / 1000.0

    @property
    def peso_no_alimentos_ton(self):
        return float(self.peso_no_alimentos_kg) / 1000.0

    @property
    def co2_evitado_ton(self):
        return float(self.co2_evitado_kg) / 1000.0


class TrazabilidadLoteFSSC(models.Model):
    constancia = models.ForeignKey(ConstanciaDonacion, on_delete=models.PROTECT, related_name='lotes_fssc')
    numero_lote_donante = models.CharField(max_length=120)
    descripcion_producto = models.CharField(max_length=255)
    fecha_caducidad = models.DateField(null=True, blank=True)
    peso_kg = models.DecimalField(max_digits=12, decimal_places=3, default=Decimal('0'))
    verificado_por_banco = models.BooleanField(default=True)
    observaciones = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['id']

    @property
    def peso_ton(self):
        return float(self.peso_kg) / 1000.0


class BitacoraAuditoria(models.Model):
    fecha_hora = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name='acciones_auditoria')
    username_snapshot = models.CharField(max_length=150)
    rol_usuario = models.CharField(max_length=50)
    accion = models.CharField(max_length=100)
    modulo = models.CharField(max_length=80)
    detalle = models.TextField()
    ip_address = models.CharField(max_length=50, blank=True, default='')

    class Meta:
        ordering = ['-fecha_hora']