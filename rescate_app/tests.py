import importlib
from decimal import Decimal
from io import StringIO

from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from .models import (
    CategoriaBanco, ConstanciaDonacion, Donante, FactorEmision, LoteImportacion, RegistroAlimento,
)
from .utils import calcular_resumen_registros

migracion_warm = importlib.import_module('rescate_app.migrations.0003_factores_epa_warm_v16')


class FactoresWarmTests(TestCase):
    """CO2e (kg) = kg del lote x factor EPA WARM v16 (MTCO2E/ton corta / 0.90718)."""

    @classmethod
    def setUpTestData(cls):
        call_command('init_data', stdout=StringIO())
        cls.usuario = User.objects.get(username='admin')
        cls.donante = Donante.objects.create(nombre='DONANTE PRUEBA')

    def _co2_de_1000_kg(self, categoria_banco):
        registro = RegistroAlimento.objects.create(
            donante=self.donante,
            categoria_banco=CategoriaBanco.objects.get(nombre=categoria_banco),
            peso_kg=Decimal('1000'),
            usuario=self.usuario,
        )
        resumen = calcular_resumen_registros(RegistroAlimento.objects.filter(pk=registro.pk))
        self.assertAlmostEqual(registro.co2_evitado, resumen['co2_evitado_kg'], places=6)
        return round(resumen['co2_evitado_kg'], 1)

    def test_carnes(self):
        self.assertEqual(self._co2_de_1000_kg('CARNICOS'), 595.3)  # 0.54 / 0.90718 = 0.5953

    def test_frutas_y_verduras(self):
        self.assertEqual(self._co2_de_1000_kg('VERDURA'), 286.6)

    def test_panaderia(self):
        self.assertEqual(self._co2_de_1000_kg('PAN GALLETAS Y CEREALES'), 1267.7)

    def test_higienicos_excluido(self):
        self.assertEqual(self._co2_de_1000_kg('HIGIENICOS'), 0)

    def test_mapa_de_categorias_sin_cambios(self):
        esperado = {
            'BASICOS': 'Abarrotes y procesados', 'ENLATADOS': 'Abarrotes y procesados',
            'BEBIDAS': 'Abarrotes y procesados', 'ABARROTES': 'Abarrotes y procesados',
            'DULCES Y CHOCOLATES': 'Abarrotes y procesados', 'LACTEOS': 'Lácteos',
            'PAN GALLETAS Y CEREALES': 'Panadería y cereales', 'CARNICOS': 'Carnes y embutidos',
            'VERDURA': 'Frutas y verduras', 'VARIOS': 'Alimentos preparados',
            'HIGIENICOS': 'Otros / No alimentario',
        }
        for cat in CategoriaBanco.objects.select_related('factor_emision'):
            self.assertEqual(cat.factor_emision.categoria, esperado[cat.nombre])
        self.assertFalse(CategoriaBanco.objects.get(nombre='HIGIENICOS').es_alimento)

    def test_fuentes_caben_en_el_campo(self):
        limite = FactorEmision._meta.get_field('fuente').max_length
        for f in FactorEmision.objects.all():
            self.assertLessEqual(len(f.fuente), limite)
            self.assertNotRegex(f.fuente, 'IPCC|DEFRA|FAO|INECC|VM0046')


class MigracionFactoresTests(TestCase):
    """La migración de datos actualiza en su lugar, es idempotente y reversible."""

    def setUp(self):
        # Estado de una base existente con el catálogo anterior.
        for nombre, (valor, fuente) in migracion_warm.FACTORES_ANTERIORES.items():
            FactorEmision.objects.create(categoria=nombre, factor_kg_co2_por_kg=valor, fuente=fuente)
        self.ids = dict(FactorEmision.objects.values_list('categoria', 'pk'))

    def test_actualiza_en_su_lugar_e_idempotente(self):
        for _ in range(2):
            migracion_warm.aplicar_factores_warm(apps, None)
        self.assertEqual(dict(FactorEmision.objects.values_list('categoria', 'pk')), self.ids)  # mismas filas
        carnes = FactorEmision.objects.get(categoria='Carnes y embutidos')
        self.assertEqual(carnes.factor_kg_co2_por_kg, Decimal('0.5953'))
        self.assertIn('EPA WARM v16, Exhibit 1-49', carnes.fuente)
        self.assertIn('Food Waste (meat only)', carnes.fuente)
        self.assertEqual(FactorEmision.objects.get(categoria='Panadería y cereales').factor_kg_co2_por_kg, Decimal('1.2677'))
        otros = FactorEmision.objects.get(categoria='Otros / No alimentario')
        self.assertEqual(otros.factor_kg_co2_por_kg, Decimal('1.10'))
        self.assertTrue(otros.fuente.startswith('No se aplica'))

    def test_nombres_sin_acentos_tambien_coinciden(self):
        FactorEmision.objects.filter(categoria='Lácteos').update(categoria='LACTEOS ')
        migracion_warm.aplicar_factores_warm(apps, None)
        self.assertEqual(FactorEmision.objects.get(categoria='LACTEOS ').factor_kg_co2_por_kg, Decimal('0.6063'))

    def test_revertir(self):
        migracion_warm.aplicar_factores_warm(apps, None)
        migracion_warm.revertir_factores(apps, None)
        self.assertEqual(FactorEmision.objects.get(categoria='Carnes y embutidos').factor_kg_co2_por_kg, Decimal('6.10'))


class RecalcularCo2eTests(TestCase):
    def test_actualiza_importaciones_y_no_toca_constancias(self):
        call_command('init_data', stdout=StringIO())
        usuario = User.objects.get(username='admin')
        donante = Donante.objects.create(nombre='DONANTE PRUEBA')
        lote = LoteImportacion.objects.create(archivo_nombre='x.xlsx', hash_sha256='0' * 64, usuario=usuario,
                                              total_co2_kg=Decimal('6100'))
        RegistroAlimento.objects.create(donante=donante, categoria_banco=CategoriaBanco.objects.get(nombre='CARNICOS'),
                                        peso_kg=Decimal('1000'), usuario=usuario, lote_importacion=lote, origen='EXCEL')
        constancia = ConstanciaDonacion.objects.create(
            folio='BAMX-UNI-2026-0001', codigo_verificacion='ABC', donante=donante, emitida_por=usuario,
            co2_evitado_kg=Decimal('6100'), desglose_json=[{'factor': 6.1, 'fuente': 'IPCC / EPA WARM / FAO'}],
        )
        call_command('recalcular_co2e', stdout=StringIO())  # sin --aplicar: no guarda
        lote.refresh_from_db()
        self.assertEqual(lote.total_co2_kg, Decimal('6100'))
        call_command('recalcular_co2e', '--aplicar', stdout=StringIO())
        lote.refresh_from_db()
        constancia.refresh_from_db()
        self.assertEqual(lote.total_co2_kg, Decimal('595.300'))
        self.assertEqual(constancia.co2_evitado_kg, Decimal('6100'))
        self.assertEqual(constancia.desglose_json[0]['factor'], 6.1)
