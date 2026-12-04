from django.urls import path
from . import views
from django.conf import settings
from django.conf.urls.static import static
urlpatterns = [
    path('', views.inicio_publico, name='inicio'),
    path('restaurante/', views.catalogo_local_publico, {'categoria': 'Restaurante'}, name='restaurante_publico'),
    path('bar/', views.catalogo_local_publico, {'categoria': 'Bar'}, name='bar_publico'),
    path('panel/administracion/', views.inicio, name='panel_admin'),
    path('panel/administracion/presentacion/', views.gestionar_contenido_inicio, name='gestionar_contenido_inicio'),

    # Autenticación de Administración
    path('login/', views.login_admin, name='login_admin'),
    path('logout/', views.logout_admin, name='logout_admin'),

    # Gestión de Usuarios y Roles (CU-03)
    path('usuarios/gestionar/', views.gestionar_usuarios, name='gestionar_usuarios'),
    
    # === AGREGAR ESTA LÍNEA PARA EDITAR ROLES ===
    path('usuarios/editar-rol/<int:usuario_id>/', views.editar_usuario_completo, name='editar_rol_usuario'),

    # Perfil y Clientes
    path('cliente/registro/', views.cliente_registro, name='cliente_registro'),
    path('cliente/recuperar-password/', views.cliente_recuperar_password, name='cliente_recuperar_password'),
    path('cliente/restablecer-password/<str:token>/', views.cliente_restablecer_password, name='cliente_restablecer_password'),
    path('cliente/portal/', views.cliente_portal, name='cliente_portal'),
    path('cliente/perfil/', views.cliente_perfil, name='cliente_perfil'),
    path('cliente/logout/', views.cliente_logout, name='cliente_logout'),

    # Módulos operacionales
    path('huespedes/registrar/', views.registrar_huesped, name='registrar_huesped'),
    path('huespedes/gestionar/', views.gestionar_huespedes, name='gestionar_huespedes'),
    path('reservas/crear/', views.crear_reserva, name='crear_reserva'),
    path('recepcion/', views.recepcion_dashboard, name='recepcion_dashboard'),
    path('recepcion/checkin/<int:reserva_id>/', views.registrar_checkin, name='registrar_checkin'),
    path('recepcion/checkout/<int:reserva_id>/', views.registrar_checkout, name='registrar_checkout'),
    path('pagos/registrar/', views.registrar_pago, name='registrar_pago'),
    path('servicios/asociar/', views.registrar_servicio_reserva, name='registrar_servicio_reserva'),
    path('servicios/gestionar/', views.gestionar_servicio, name='gestionar_servicio'),
    path('productos-locales/gestionar/', views.gestionar_producto_local, name='gestionar_producto_local'),
    path('facturas/reserva/<int:reserva_id>/', views.imprimir_factura_reserva, name='imprimir_factura_reserva'),
    path('reportes/', views.dashboard_reportes, name='dashboard_reportes'),

    path('recepcion/confirmar/<int:reserva_id>/', views.confirmar_reserva_recepcion, name='confirmar_reserva_recepcion'),
    path('recepcion/editar-reserva/<int:reserva_id>/', views.editar_reserva_completa, name='editar_reserva_completa'),
    path('alojamientos/gestionar/', views.gestionar_alojamiento, name='gestionar_alojamiento'),
    path('habitaciones/gestionar/', views.gestionar_habitacion, name='gestionar_habitacion'),
]



if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)