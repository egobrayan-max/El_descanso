from django.core.validators import MinValueValidator
from django.db import migrations, models
from decimal import Decimal


def guardar_tarifas_actuales_como_referencia(apps, schema_editor):
    db_alias = schema_editor.connection.alias
    Reserva = apps.get_model('alojamiento', 'Reserva')
    ServicioReserva = apps.get_model('alojamiento', 'ServicioReserva')

    for reserva in Reserva.objects.using(db_alias).select_related('habitacion').iterator():
        Reserva.objects.using(db_alias).filter(pk=reserva.pk).update(
            tarifa_noche=reserva.habitacion.precio,
        )

    for item in ServicioReserva.objects.using(db_alias).select_related('servicio').iterator():
        ServicioReserva.objects.using(db_alias).filter(pk=item.pk).update(
            precio_unitario=item.servicio.precio,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('alojamiento', '0019_contenidoinicio_imagen_instalacion_1_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='reserva',
            name='tarifa_noche',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='servicioreserva',
            name='precio_unitario',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True),
        ),
        migrations.AlterField(
            model_name='pago',
            name='valor',
            field=models.DecimalField(
                decimal_places=2,
                max_digits=10,
                validators=[MinValueValidator(Decimal('0.01'))],
            ),
        ),
        migrations.AlterField(
            model_name='pago',
            name='metodo',
            field=models.CharField(
                choices=[
                    ('Efectivo', 'Efectivo'),
                    ('Tarjeta', 'Tarjeta de crédito / débito'),
                    ('Transferencia', 'Transferencia / Nequi / Daviplata'),
                ],
                max_length=50,
            ),
        ),
        migrations.AlterField(
            model_name='servicioreserva',
            name='cantidad',
            field=models.IntegerField(default=1, validators=[MinValueValidator(1)]),
        ),
        migrations.RunPython(
            guardar_tarifas_actuales_como_referencia,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name='reserva',
            name='tarifa_noche',
            field=models.DecimalField(decimal_places=2, max_digits=10),
        ),
        migrations.AlterField(
            model_name='servicioreserva',
            name='precio_unitario',
            field=models.DecimalField(decimal_places=2, max_digits=10),
        ),
    ]
