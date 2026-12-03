from decimal import Decimal
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from rescate_app.models import ConfiguracionBanco, FactorEmision, CategoriaBanco


class Command(BaseCommand):
    help = 'Inicializa cuenta admin, configuración del banco, factores y categorías BAMX'

    def handle(self, *args, **kwargs):
        if not User.objects.filter(username='admin').exists():
            User.objects.create_superuser('admin', 'admin@bamxveracruz.org', 'rescate2026')
            self.stdout.write(self.style.SUCCESS('Usuario admin creado (admin / rescate2026)'))

        if not ConfiguracionBanco.objects.exists():
            ConfiguracionBanco.objects.create(
                nombre_comercial='Banco de Alimentos de Veracruz',
                firmante_cargo='Dirección Operativa',
                url_base_verificacion='http://localhost',
            )

        # EPA WARM v16, Exhibit 1-49, col. (e), "Landfills with LFG Recovery and
        # Flaring" (MTCO2E/tonelada corta) / 0.90718 = kg CO2e/kg.
        # Debe coincidir con la migración 0003_factores_epa_warm_v16, que
        # actualiza las bases existentes (get_or_create no sobrescribe).
        warm = 'EPA WARM v16, Exhibit 1-49 (col. e, rellenos con recuperación y quema de gas); material: {}; conversión /0.90718'
        factores = [
            ('Carnes y embutidos', Decimal('0.5953'), warm.format('Food Waste (meat only)')),
            ('Lácteos', Decimal('0.6063'), warm.format('Dairy Products')),
            ('Alimentos preparados', Decimal('0.6283'), warm.format('Food Waste')),
            ('Panadería y cereales', Decimal('1.2677'), warm.format('Bread')),
            ('Abarrotes y procesados', Decimal('0.6283'), warm.format('Food Waste (non-meat)')),
            ('Frutas y verduras', Decimal('0.2866'), warm.format('Fruits and Vegetables')),
            # Excluido del cálculo (HIGIENICOS tiene es_alimento=False); el valor no se aplica.
            ('Otros / No alimentario', Decimal('1.10'), 'No se aplica: categoría excluida del cálculo de CO2e'),
        ]
        f_map = {}
        for cat, val, fuente in factores:
            obj, _ = FactorEmision.objects.get_or_create(
                categoria=cat,
                defaults={'factor_kg_co2_por_kg': val, 'fuente': fuente, 'vigencia': '2026'}
            )
            f_map[cat] = obj

        categorias_bamx = [
            ('BASICOS', 'Abarrotes y procesados', True),
            ('LACTEOS', 'Lácteos', True),
            ('ENLATADOS', 'Abarrotes y procesados', True),
            ('BEBIDAS', 'Abarrotes y procesados', True),
            ('PAN GALLETAS Y CEREALES', 'Panadería y cereales', True),
            ('ABARROTES', 'Abarrotes y procesados', True),
            ('DULCES Y CHOCOLATES', 'Abarrotes y procesados', True),
            ('HIGIENICOS', 'Otros / No alimentario', False),
            ('CARNICOS', 'Carnes y embutidos', True),
            ('VERDURA', 'Frutas y verduras', True),
            ('VARIOS', 'Alimentos preparados', True),
        ]
        for nombre, f_cat, es_alimento in categorias_bamx:
            CategoriaBanco.objects.get_or_create(
                nombre=nombre,
                defaults={'factor_emision': f_map[f_cat], 'es_alimento': es_alimento}
            )
        self.stdout.write(self.style.SUCCESS('Catálogos iniciales verificados correctamente.'))