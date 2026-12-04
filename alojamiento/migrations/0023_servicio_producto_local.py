from django.db import migrations, models
import django.db.models.deletion


def crear_servicios_para_productos_existentes(apps, schema_editor):
    ProductoLocal = apps.get_model('alojamiento', 'ProductoLocal')
    Servicio = apps.get_model('alojamiento', 'Servicio')

    for producto in ProductoLocal.objects.all().iterator():
        Servicio.objects.create(
            nombre=producto.nombre,
            descripcion=producto.descripcion or f'Producto de {producto.categoria.lower()}',
            precio=producto.precio,
            producto_local_id=producto.pk,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('alojamiento', '0022_productolocal'),
    ]

    operations = [
        migrations.AddField(
            model_name='servicio',
            name='producto_local',
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='servicio_adicional',
                to='alojamiento.productolocal',
            ),
        ),
        migrations.RunPython(crear_servicios_para_productos_existentes, migrations.RunPython.noop),
    ]
