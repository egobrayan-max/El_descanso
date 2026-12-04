from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('alojamiento', '0015_reserva_estado_alter_alojamiento_id_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='huesped',
            name='apellido',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='huesped',
            name='nacionalidad',
            field=models.CharField(default='Colombiana', max_length=80),
        ),
        migrations.AlterField(
            model_name='huesped',
            name='tipo_documento',
            field=models.CharField(
                choices=[
                    ('CC', 'Cédula de Ciudadanía (CC)'),
                    ('TI', 'Tarjeta de Identidad (TI)'),
                    ('RC', 'Registro Civil (RC)'),
                    ('CE', 'Cédula de Extranjería (CE)'),
                    ('PASAPORTE', 'Pasaporte'),
                    ('PEP', 'Permiso Especial de Permanencia (PEP)'),
                    ('PPT', 'Permiso por Protección Temporal (PPT)'),
                    ('DIPLOMATICO', 'Documento diplomático'),
                    ('OTRO', 'Otro documento de identidad'),
                ],
                default='CC',
                max_length=20,
            ),
        ),
    ]
