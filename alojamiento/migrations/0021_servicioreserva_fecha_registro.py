from django.db import migrations, models
import django.utils.timezone


def asignar_fecha_de_referencia(apps, schema_editor):
    db_alias = schema_editor.connection.alias
    ServicioReserva = apps.get_model('alojamiento', 'ServicioReserva')

    for item in ServicioReserva.objects.using(db_alias).select_related('reserva').iterator():
        ServicioReserva.objects.using(db_alias).filter(pk=item.pk).update(
            fecha_registro=item.reserva.fecha_entrada,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('alojamiento', '0020_tarifas_historicas_y_validacion_pagos'),
    ]

    operations = [
        migrations.AddField(
            model_name='servicioreserva',
            name='fecha_registro',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(
            asignar_fecha_de_referencia,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name='servicioreserva',
            name='fecha_registro',
            field=models.DateField(default=django.utils.timezone.localdate),
        ),
    ]
