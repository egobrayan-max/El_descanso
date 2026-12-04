from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('alojamiento', '0023_servicio_producto_local'),
    ]

    operations = [
        migrations.AddField(
            model_name='productolocal',
            name='imagen',
            field=models.ImageField(blank=True, null=True, upload_to='productos_locales/'),
        ),
    ]
