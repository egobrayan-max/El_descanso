
from django.contrib import admin
from .models import (
    Alojamiento,
    TipoHabitacion,
    Habitacion,
    Huesped,
    Reserva,
    Pago,
    Servicio,
    ServicioReserva,
)


@admin.register(Alojamiento)
class AlojamientoAdmin(admin.ModelAdmin):
    list_display = ('id', 'nombre')
    search_fields = ('nombre',)


@admin.register(TipoHabitacion)
class TipoHabitacionAdmin(admin.ModelAdmin):
    list_display = ('id', 'nombre')
    search_fields = ('nombre',)


@admin.register(Habitacion)
class HabitacionAdmin(admin.ModelAdmin):
    list_display = ('id', 'numero', 'alojamiento', 'tipo', 'capacidad', 'estado')
    search_fields = ('numero',)
    list_filter = ('estado', 'tipo', 'alojamiento')


@admin.register(Huesped)
class HuespedAdmin(admin.ModelAdmin):
    list_display = ('id', 'nombre', 'documento', 'telefono', 'correo')
    search_fields = ('nombre', 'documento')


@admin.register(Reserva)
class ReservaAdmin(admin.ModelAdmin):
    list_display = ('id', 'huesped', 'habitacion', 'fecha_entrada', 'fecha_salida')
    search_fields = ('huesped__nombre', 'habitacion__numero')
    list_filter = ('fecha_entrada', 'fecha_salida')


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = ('id', 'reserva', 'valor', 'fecha', 'metodo')
    search_fields = ('reserva__huesped__nombre', 'metodo')
    list_filter = ('fecha', 'metodo')


@admin.register(Servicio)
class ServicioAdmin(admin.ModelAdmin):
    list_display = ('id', 'nombre', 'descripcion', 'precio')
    search_fields = ('nombre',)


@admin.register(ServicioReserva)
class ServicioReservaAdmin(admin.ModelAdmin):
    list_display = ('id', 'reserva', 'servicio', 'cantidad', 'fecha_registro', 'precio_unitario')
    search_fields = ('servicio__nombre', 'reserva__huesped__nombre')
