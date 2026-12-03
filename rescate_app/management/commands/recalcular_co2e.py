from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from rescate_app.models import LoteImportacion


class Command(BaseCommand):
    help = (
        'Recalcula el CO2e guardado en el resumen de cada importación de Excel '
        '(LoteImportacion.total_co2_kg) con los factores de emisión vigentes. '
        'El CO2e de cada registro se calcula al vuelo y no necesita recalcularse. '
        'NO modifica constancias emitidas: conservan su snapshot. '
        'Sin --aplicar solo muestra los cambios.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Guarda los cambios (por defecto solo los muestra).')

    def handle(self, *args, aplicar=False, **kwargs):
        cambios = 0
        lotes = LoteImportacion.objects.prefetch_related('registros__categoria_banco__factor_emision')
        with transaction.atomic():
            for lote in lotes:
                # Igual que en la importación: todos los registros del lote; solo los
                # alimentarios suman CO2e (los no alimentarios quedan excluidos).
                total = sum(
                    (r.peso_kg * r.categoria_banco.factor_emision.factor_kg_co2_por_kg
                     for r in lote.registros.all() if r.categoria_banco.es_alimento),
                    Decimal('0'),
                ).quantize(Decimal('0.001'))
                anterior = lote.total_co2_kg.quantize(Decimal('0.001'))
                if total != anterior:
                    cambios += 1
                    self.stdout.write(f'Lote #{lote.pk} "{lote.archivo_nombre}": {anterior} -> {total} kg CO2e')
                    if aplicar:
                        lote.total_co2_kg = total
                        lote.save(update_fields=['total_co2_kg'])
        if aplicar:
            self.stdout.write(self.style.SUCCESS(f'{cambios} importaciones actualizadas. Constancias sin cambios.'))
        else:
            self.stdout.write(self.style.WARNING(f'{cambios} importaciones cambiarían. Nada guardado; usa --aplicar para guardar.'))
