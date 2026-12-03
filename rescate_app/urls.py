from django.urls import path
from . import views

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),

    path('', views.registro_lotes, name='registro_lotes'),
    path('cancelar-registro/<int:pk>/', views.cancelar_registro, name='cancelar_registro'),
    path('cancelar-importacion/<int:pk>/', views.cancelar_importacion, name='cancelar_importacion'),

    path('motor-calculo/', views.motor_calculo, name='motor_calculo'),

    path('constancias/', views.constancias_panel, name='constancias'),
    path('constancias/emitir/', views.emitir_constancia, name='emitir_constancia'),
    path('constancias/<int:pk>/', views.ver_constancia, name='ver_constancia'),
    path('constancias/<int:pk>/cancelar/', views.cancelar_constancia, name='cancelar_constancia'),
    path('constancias/exportar-csv/', views.exportar_csv, name='exportar_csv'),
    path('configurar-banco/', views.configurar_banco, name='configurar_banco'),
    path('configurar-donante/', views.configurar_donante, name='configurar_donante'),

    path('verificar-constancia/', views.verificar_constancia, name='verificar_constancia'),

    path('auditoria/', views.bitacora_auditoria, name='auditoria'),
    path('cuentas/', views.gestionar_cuentas, name='cuentas'),
    path('cuentas/<int:pk>/editar/', views.editar_cuenta, name='editar_cuenta'),
]