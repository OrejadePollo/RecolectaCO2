from django.contrib import admin
from django.urls import path
from rescate_app import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('crear-cuenta/', views.crear_cuenta_view, name='crear_cuenta'),
    path('editar-cuenta/<int:pk>/', views.editar_cuenta_view, name='editar_cuenta'),
    path('', views.registro_view, name='registro'),
    path('registrar-alimento/', views.registrar_alimento, name='registrar_alimento'),
    path('desactivar-registro/<int:pk>/', views.desactivar_registro, name='desactivar_registro'),
    path('anular-importacion/<int:pk>/', views.anular_importacion_view, name='anular_importacion'),
    path('motor-calculo/', views.motor_calculo_view, name='motor_calculo'),
    path('constancias-esg/', views.constancias_esg_view, name='constancias_esg'),
    path('constancias-esg/emitir/', views.emitir_constancia_view, name='emitir_constancia'),
    path('constancias-esg/ver/<str:folio>/', views.ver_constancia_view, name='ver_constancia'),
    path('constancias-esg/anular/<int:pk>/', views.anular_constancia_view, name='anular_constancia'),
    path('constancias-esg/config-banco/', views.guardar_config_banco_view, name='guardar_config_banco'),
    path('constancias-esg/donante-fiscal/<int:pk>/', views.guardar_donante_fiscal_view, name='guardar_donante_fiscal'),
    path('verificar-constancia/', views.verificar_constancia_view, name='verificar_constancia'),
    path('exportar-csv/', views.exportar_csv, name='exportar_csv'),
]