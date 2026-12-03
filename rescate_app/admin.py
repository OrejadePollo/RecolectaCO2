from django.contrib import admin
from .models import (
    ConfiguracionBanco, Donante, FactorEmision, CategoriaBanco,
    LoteImportacion, RegistroAlimento, ConstanciaDonacion,
    TrazabilidadLoteFSSC, BitacoraAuditoria
)

admin.site.register(ConfiguracionBanco)
admin.site.register(Donante)
admin.site.register(FactorEmision)
admin.site.register(CategoriaBanco)
admin.site.register(LoteImportacion)
admin.site.register(RegistroAlimento)
admin.site.register(ConstanciaDonacion)
admin.site.register(TrazabilidadLoteFSSC)
admin.site.register(BitacoraAuditoria)