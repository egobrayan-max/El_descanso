from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.urls import path, include

urlpatterns = [
    # Ruta del panel de administración de Django
    path('admin/', admin.site.urls),

    # Rutas de la aplicación alojamiento
    path('', include('alojamiento.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
