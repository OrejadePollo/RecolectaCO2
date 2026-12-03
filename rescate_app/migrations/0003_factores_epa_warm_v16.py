"""Actualiza los factores de emisión a EPA WARM v16 (Exhibit 1-49).

Fuente: EPA WARM v16, Exhibit 1-49, columna (e) "Net GHG Emissions from
Landfilling", subcolumna "Landfills with LFG Recovery and Flaring", en MTCO2E
por tonelada corta. Conversión a kg CO2e/kg: valor / 0.90718 (redondeo a 4
decimales).

- Actualiza en su lugar (por nombre de categoría) las filas que ya existen; no
  borra ni crea filas, porque CategoriaBanco las referencia con PROTECT. En una
  base nueva no hay filas todavía y init_data las crea ya con estos valores.
- Es idempotente: correrla varias veces deja el mismo resultado.
- No toca constancias emitidas: guardan su propio snapshot de factores.
"""
import unicodedata
from decimal import Decimal

from django.db import migrations

FUENTE_WARM = (
    'EPA WARM v16, Exhibit 1-49 (col. e, rellenos con recuperación y quema de gas); '
    'material: {material}; conversión /0.90718'
)
FUENTE_NO_APLICA = 'No se aplica: categoría excluida del cálculo de CO2e'

# categoría de factor -> (kg CO2e/kg, material WARM, MTCO2E/tonelada corta)
FACTORES_WARM = {
    'Carnes y embutidos': (Decimal('0.5953'), 'Food Waste (meat only)', '0.54'),
    'Frutas y verduras': (Decimal('0.2866'), 'Fruits and Vegetables', '0.26'),
    'Lácteos': (Decimal('0.6063'), 'Dairy Products', '0.55'),
    'Panadería y cereales': (Decimal('1.2677'), 'Bread', '1.15'),
    'Abarrotes y procesados': (Decimal('0.6283'), 'Food Waste (non-meat)', '0.57'),
    'Alimentos preparados': (Decimal('0.6283'), 'Food Waste', '0.57'),
}
NO_ALIMENTARIO = 'Otros / No alimentario'

# Valores anteriores (init_data original), solo para revertir la migración.
FACTORES_ANTERIORES = {
    'Carnes y embutidos': (Decimal('6.10'), 'IPCC / EPA WARM / FAO'),
    'Lácteos': (Decimal('3.20'), 'IPCC / DEFRA / FAO'),
    'Alimentos preparados': (Decimal('2.50'), 'EPA WARM / DEFRA'),
    'Panadería y cereales': (Decimal('1.60'), 'EPA WARM / FAO'),
    'Abarrotes y procesados': (Decimal('1.45'), 'DEFRA / INECC'),
    'Frutas y verduras': (Decimal('0.90'), 'IPCC / EPA WARM'),
    'Otros / No alimentario': (Decimal('1.10'), 'INECC / SEMARNAT'),
}


def _clave(nombre):
    """Compara nombres sin distinguir mayúsculas, acentos ni espacios extra."""
    sin_acentos = unicodedata.normalize('NFKD', nombre or '').encode('ascii', 'ignore').decode('ascii')
    return ' '.join(sin_acentos.lower().split())


def aplicar_factores_warm(apps, schema_editor):
    FactorEmision = apps.get_model('rescate_app', 'FactorEmision')
    nuevos = {_clave(k): v for k, v in FACTORES_WARM.items()}
    for factor in FactorEmision.objects.all():
        clave = _clave(factor.categoria)
        if clave in nuevos:
            valor, material, _ = nuevos[clave]
            factor.factor_kg_co2_por_kg = valor
            factor.fuente = FUENTE_WARM.format(material=material)
            factor.save(update_fields=['factor_kg_co2_por_kg', 'fuente'])
        elif clave == _clave(NO_ALIMENTARIO):
            # Sigue excluido del cálculo (es_alimento=False); solo se aclara la fuente.
            factor.fuente = FUENTE_NO_APLICA
            factor.save(update_fields=['fuente'])


def revertir_factores(apps, schema_editor):
    FactorEmision = apps.get_model('rescate_app', 'FactorEmision')
    anteriores = {_clave(k): v for k, v in FACTORES_ANTERIORES.items()}
    for factor in FactorEmision.objects.all():
        clave = _clave(factor.categoria)
        if clave in anteriores:
            valor, fuente = anteriores[clave]
            factor.factor_kg_co2_por_kg = valor
            factor.fuente = fuente
            factor.save(update_fields=['factor_kg_co2_por_kg', 'fuente'])


class Migration(migrations.Migration):

    dependencies = [
        ('rescate_app', '0002_factor_cuatro_decimales'),
    ]

    operations = [
        migrations.RunPython(aplicar_factores_warm, revertir_factores),
    ]
