from django.db import models
from django.db import transaction
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from datetime import date
from decimal import Decimal
from django.utils import timezone

# -----------------------------------------------------------------------------
# 1. ALOJAMIENTO Y TIPOS
# -----------------------------------------------------------------------------
class Alojamiento(models.Model):
    nombre = models.CharField(max_length=100)

    def __str__(self):
        return self.nombre


class TipoHabitacion(models.Model):
    nombre = models.CharField(max_length=100)

    def __str__(self):
        return self.nombre


# -----------------------------------------------------------------------------
# 2. HABITACIÓN
# -----------------------------------------------------------------------------
class Habitacion(models.Model):
    ESTADOS = [
        ('Disponible', 'Disponible'),
        ('Ocupada', 'Ocupada'),
        ('Mantenimiento', 'Mantenimiento'),
    ]

    numero = models.CharField(max_length=10)
    alojamiento = models.ForeignKey(Alojamiento, on_delete=models.CASCADE)
    tipo = models.ForeignKey(TipoHabitacion, on_delete=models.CASCADE)
    capacidad = models.IntegerField()
    precio = models.DecimalField(max_digits=10, decimal_places=2, default=80000)
    descripcion = models.TextField(blank=True, default='')
    imagen = models.ImageField(upload_to='habitaciones/', blank=True, null=True)
    estado = models.CharField(
        max_length=20,
        choices=ESTADOS,
        default='Disponible'
    )

    def __str__(self):
        return f"Habitación {self.numero} - {self.alojamiento.nombre}"
# -----------------------------------------------------------------------------
# 3. HUÉSPED
# -----------------------------------------------------------------------------
class ContenidoInicio(models.Model):
    imagen_principal = models.ImageField(upload_to='inicio/', blank=True, null=True)
    titulo_promocion_izquierda = models.CharField(max_length=100, blank=True)
    descripcion_promocion_izquierda = models.CharField(max_length=180, blank=True)
    imagen_promocion_izquierda = models.ImageField(upload_to='promociones/', blank=True, null=True)
    titulo_promocion_derecha = models.CharField(max_length=100, blank=True)
    descripcion_promocion_derecha = models.CharField(max_length=180, blank=True)
    imagen_promocion_derecha = models.ImageField(upload_to='promociones/', blank=True, null=True)
    imagen_instalacion_1 = models.ImageField(upload_to='instalaciones/', blank=True, null=True)
    imagen_instalacion_2 = models.ImageField(upload_to='instalaciones/', blank=True, null=True)
    imagen_instalacion_3 = models.ImageField(upload_to='instalaciones/', blank=True, null=True)

    def __str__(self):
        return 'Contenido de la página de inicio'


class Huesped(models.Model):
    TIPOS_DOCUMENTO = [
        ('CC', 'Cédula de Ciudadanía (CC)'),
        ('TI', 'Tarjeta de Identidad (TI)'),
        ('RC', 'Registro Civil (RC)'),
        ('CE', 'Cédula de Extranjería (CE)'),
        ('PASAPORTE', 'Pasaporte'),
        ('PEP', 'Permiso Especial de Permanencia (PEP)'),
        ('PPT', 'Permiso por Protección Temporal (PPT)'),
        ('DIPLOMATICO', 'Documento diplomático'),
        ('OTRO', 'Otro documento de identidad'),
    ]

    NACIONALIDADES = [
        ('Colombiana', 'Colombiana'),
        ('Venezolana', 'Venezolana'),
        ('Ecuatoriana', 'Ecuatoriana'),
        ('Peruana', 'Peruana'),
        ('Boliviana', 'Boliviana'),
        ('Brasileña', 'Brasileña'),
        ('Chilena', 'Chilena'),
        ('Argentina', 'Argentina'),
        ('Uruguaya', 'Uruguaya'),
        ('Paraguaya', 'Paraguaya'),
        ('Mexicana', 'Mexicana'),
        ('Estadounidense', 'Estadounidense'),
        ('Canadiense', 'Canadiense'),
        ('Panameña', 'Panameña'),
        ('Costarricense', 'Costarricense'),
        ('Nicaragüense', 'Nicaragüense'),
        ('Hondureña', 'Hondureña'),
        ('Salvadoreña', 'Salvadoreña'),
        ('Guatemalteca', 'Guatemalteca'),
        ('Dominicana', 'Dominicana'),
        ('Cubana', 'Cubana'),
        ('Puertorriqueña', 'Puertorriqueña'),
        ('Española', 'Española'),
        ('Francesa', 'Francesa'),
        ('Italiana', 'Italiana'),
        ('Alemana', 'Alemana'),
        ('Británica', 'Británica'),
        ('Portuguesa', 'Portuguesa'),
        ('China', 'China'),
        ('Japonesa', 'Japonesa'),
        ('India', 'India'),
        ('Otra', 'Otra nacionalidad'),
    ]

    nombre = models.CharField(max_length=100)
    apellido = models.CharField(max_length=100, blank=True, default='')
    tipo_documento = models.CharField(
        max_length=20, 
        choices=TIPOS_DOCUMENTO, 
        default='CC'
    )
    documento = models.CharField(max_length=20, unique=True)
    telefono = models.CharField(max_length=20)
    correo = models.EmailField(unique=True)
    nacionalidad = models.CharField(max_length=80, default='Colombiana')
    password = models.CharField(max_length=128, null=True, blank=True)

    @property
    def nombre_completo(self):
        return f'{self.nombre} {self.apellido}'.strip()

    def __str__(self):
        return f"{self.nombre_completo} ({self.tipo_documento}: {self.documento})"
# -----------------------------------------------------------------------------
# 4. RESERVA
# -----------------------------------------------------------------------------
class Reserva(models.Model):
    ESTADOS = [
        ('Pendiente', 'Pendiente'),
        ('Confirmada', 'Confirmada'),
        ('Activa', 'Activa'),
        ('Finalizada', 'Finalizada'),
        ('Cancelada', 'Cancelada'),
    ]

    huesped = models.ForeignKey(Huesped, on_delete=models.CASCADE)
    habitacion = models.ForeignKey(Habitacion, on_delete=models.CASCADE)
    fecha_entrada = models.DateField()
    fecha_salida = models.DateField()
    tarifa_noche = models.DecimalField(max_digits=10, decimal_places=2)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='Pendiente')

    def clean(self):
        # 1. Validar que la fecha de entrada no sea anterior al día de hoy
        if self.fecha_entrada and self.fecha_entrada < timezone.localdate():
            raise ValidationError(
                "La fecha de entrada no puede ser anterior al día de hoy."
            )

        # 2. Validar que la fecha de salida sea posterior a la de entrada
        if self.fecha_entrada and self.fecha_salida:
            if self.fecha_salida <= self.fecha_entrada:
                raise ValidationError(
                    "La fecha de salida debe ser posterior a la fecha de entrada."
                )

            # Un huésped no puede ocupar dos habitaciones distintas durante el mismo período.
            reservas_huesped_cruzadas = Reserva.objects.filter(
                huesped=self.huesped,
                estado__in=['Pendiente', 'Confirmada', 'Activa'],
                fecha_entrada__lt=self.fecha_salida,
                fecha_salida__gt=self.fecha_entrada,
            )

            if self.pk:
                reservas_huesped_cruzadas = reservas_huesped_cruzadas.exclude(pk=self.pk)

            if reservas_huesped_cruzadas.exists():
                raise ValidationError(
                    "Este huésped ya tiene una reserva en las fechas seleccionadas. "
                    "No puede reservar dos habitaciones al mismo tiempo."
                )

            # 3. Buscar reservas que se crucen en la misma habitación
            if self.habitacion.estado == 'Mantenimiento':
                raise ValidationError(
                    'No se puede reservar una habitacion en mantenimiento.'
                )

            reservas_cruzadas = Reserva.objects.filter(
                habitacion=self.habitacion,
                estado__in=['Pendiente', 'Confirmada', 'Activa'],
                fecha_entrada__lt=self.fecha_salida,
                fecha_salida__gt=self.fecha_entrada
            )

            if self.pk:
                reservas_cruzadas = reservas_cruzadas.exclude(pk=self.pk)

            if reservas_cruzadas.exists():
                raise ValidationError(
                    "Esta habitación ya tiene una reserva en las fechas seleccionadas."
                )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.habitacion_id:
                self.habitacion = Habitacion.objects.select_for_update().get(pk=self.habitacion_id)
                if self._state.adding:
                    self.tarifa_noche = self.habitacion.precio
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f"Reserva #{self.pk} - {self.huesped.nombre_completo}"


# -----------------------------------------------------------------------------
# 5. PAGO (Modelo que faltaba)
# -----------------------------------------------------------------------------
class Pago(models.Model):
    METODOS = [
        ('Efectivo', 'Efectivo'),
        ('Tarjeta', 'Tarjeta de crédito / débito'),
        ('Transferencia', 'Transferencia / Nequi / Daviplata'),
    ]

    reserva = models.ForeignKey(Reserva, on_delete=models.CASCADE)
    valor = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    fecha = models.DateField(default=date.today)
    metodo = models.CharField(max_length=50, choices=METODOS)

    def clean(self):
        if self.reserva_id and self.reserva.estado == 'Cancelada':
            raise ValidationError({'reserva': 'No se pueden registrar pagos para una reserva cancelada.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Pago #{self.pk} - ${self.valor}"


# -----------------------------------------------------------------------------
# 6. SERVICIOS
# -----------------------------------------------------------------------------
class Servicio(models.Model):
    nombre = models.CharField(max_length=100)
    descripcion = models.CharField(max_length=200)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    producto_local = models.OneToOneField(
        'ProductoLocal',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='servicio_adicional',
    )

    def __str__(self):
        return self.nombre


class ProductoLocal(models.Model):
    CATEGORIAS = [
        ('Restaurante', 'Restaurante'),
        ('Bar', 'Bar'),
    ]
    ESTADOS = [
        ('Disponible', 'Disponible'),
        ('No disponible', 'No disponible'),
    ]

    categoria = models.CharField(max_length=20, choices=CATEGORIAS)
    nombre = models.CharField(max_length=100)
    descripcion = models.CharField(max_length=200, blank=True, default='')
    precio = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    estado = models.CharField(max_length=20, choices=ESTADOS, default='Disponible')
    imagen = models.ImageField(upload_to='productos_locales/', blank=True, null=True)

    def __str__(self):
        return f'{self.categoria}: {self.nombre}'


class ServicioReserva(models.Model):
    reserva = models.ForeignKey(Reserva, on_delete=models.CASCADE)
    servicio = models.ForeignKey(Servicio, on_delete=models.CASCADE)
    cantidad = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    fecha_registro = models.DateField(default=timezone.localdate)

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.servicio = Servicio.objects.get(pk=self.servicio_id)
            self.precio_unitario = self.servicio.precio
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.servicio.nombre} - Reserva #{self.reserva.id}"
