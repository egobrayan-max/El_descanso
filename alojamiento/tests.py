from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    Alojamiento,
    Habitacion,
    Huesped,
    Pago,
    Reserva,
    Servicio,
    ServicioReserva,
    TipoHabitacion,
)
from .views import _habitaciones_disponibles_para_fechas


class GestionUsuariosTests(TestCase):
    def setUp(self):
        self.superusuario = User.objects.create_superuser(
            username='superadmin',
            email='admin@hotel.test',
            password='Secure-Hotel-Admin-2026!',
        )
        self.colaborador = User.objects.create_user(
            username='recepcion',
            email='recepcion@hotel.test',
            password='Initial-Hotel-Password-2026!',
            first_name='Ana',
            last_name='Lopez',
        )
        self.colaborador.groups.add(Group.objects.create(name='Recepcionista'))
        self.url_edicion = reverse('editar_rol_usuario', args=[self.colaborador.pk])

    def datos_edicion(self, **cambios):
        datos = {
            'username': 'recepcion',
            'first_name': 'Ana',
            'last_name': 'Lopez',
            'email': 'recepcion@hotel.test',
            'rol': 'Recepcionista',
            'is_active': '1',
            'password': '',
            'password_confirmation': '',
        }
        datos.update(cambios)
        return datos

    def test_usuario_no_superusuario_no_puede_editar_colaborador(self):
        administrador_operativo = User.objects.create_user(
            username='admin_operativo',
            password='Secure-Operational-Password-2026!',
        )
        administrador_operativo.groups.add(Group.objects.create(name='Administrador'))
        self.client.force_login(administrador_operativo)

        response = self.client.post(
            self.url_edicion,
            self.datos_edicion(username='intruso'),
        )

        self.assertEqual(response.status_code, 302)
        self.colaborador.refresh_from_db()
        self.assertEqual(self.colaborador.username, 'recepcion')

    def test_superusuario_edita_datos_rol_estado_y_restablece_contrasena(self):
        self.client.force_login(self.superusuario)

        response = self.client.post(
            self.url_edicion,
            self.datos_edicion(
                username='ana.recepcion',
                first_name='Ana Maria',
                last_name='Gomez',
                email='ana@hotel.test',
                rol='Gerente',
                is_active='0',
                password='New-Hotel-Password-2026!',
                password_confirmation='New-Hotel-Password-2026!',
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.colaborador.refresh_from_db()
        self.assertEqual(self.colaborador.username, 'ana.recepcion')
        self.assertEqual(self.colaborador.first_name, 'Ana Maria')
        self.assertEqual(self.colaborador.last_name, 'Gomez')
        self.assertEqual(self.colaborador.email, 'ana@hotel.test')
        self.assertFalse(self.colaborador.is_active)
        self.assertTrue(self.colaborador.check_password('New-Hotel-Password-2026!'))
        self.assertEqual(list(self.colaborador.groups.values_list('name', flat=True)), ['Gerente'])

    def test_campos_de_contrasena_vacios_conservan_la_contrasena(self):
        hash_original = self.colaborador.password
        self.client.force_login(self.superusuario)

        response = self.client.post(self.url_edicion, self.datos_edicion())

        self.assertEqual(response.status_code, 302)
        self.colaborador.refresh_from_db()
        self.assertEqual(self.colaborador.password, hash_original)

    def test_superusuario_no_puede_editarse_desde_el_formulario_de_colaboradores(self):
        self.client.force_login(self.superusuario)
        url = reverse('editar_rol_usuario', args=[self.superusuario.pk])

        response = self.client.post(url, self.datos_edicion(username='cambiado'))

        self.assertEqual(response.status_code, 404)
        self.superusuario.refresh_from_db()
        self.assertEqual(self.superusuario.username, 'superadmin')


class DisponibilidadReservasTests(TestCase):
    def setUp(self):
        alojamiento = Alojamiento.objects.create(nombre='Hotel de prueba')
        tipo = TipoHabitacion.objects.create(nombre='Sencilla')
        self.habitacion = Habitacion.objects.create(
            numero='101',
            alojamiento=alojamiento,
            tipo=tipo,
            capacidad=2,
            precio='100000.00',
        )
        self.huesped = Huesped.objects.create(
            nombre='Laura',
            apellido='Perez',
            tipo_documento='CC',
            documento='TEST-1001',
            telefono='3000000000',
            correo='laura.test@example.com',
            nacionalidad='Colombiana',
        )
        self.fecha_entrada = timezone.localdate() + timedelta(days=10)
        self.fecha_salida = self.fecha_entrada + timedelta(days=2)

    def crear_reserva(self, estado='Pendiente', fecha_entrada=None, fecha_salida=None):
        return Reserva.objects.create(
            huesped=self.huesped,
            habitacion=self.habitacion,
            fecha_entrada=fecha_entrada or self.fecha_entrada,
            fecha_salida=fecha_salida or self.fecha_salida,
            estado=estado,
        )

    def test_reserva_cancelada_no_bloquea_las_mismas_fechas(self):
        self.crear_reserva(estado='Cancelada')

        nueva_reserva = self.crear_reserva()

        self.assertEqual(nueva_reserva.estado, 'Pendiente')

    def test_reserva_activa_bloquea_fechas_que_se_cruzan(self):
        self.crear_reserva(estado='Confirmada')

        with self.assertRaises(ValidationError):
            self.crear_reserva(
                fecha_entrada=self.fecha_entrada + timedelta(days=1),
                fecha_salida=self.fecha_salida + timedelta(days=1),
            )

    def test_huesped_no_puede_reservar_dos_habitaciones_en_el_mismo_periodo(self):
        reserva = self.crear_reserva()
        otra_habitacion = Habitacion.objects.create(
            numero='102',
            alojamiento=self.habitacion.alojamiento,
            tipo=self.habitacion.tipo,
            capacidad=2,
            precio='100000.00',
        )

        with self.assertRaisesMessage(ValidationError, 'No puede reservar dos habitaciones'):
            Reserva.objects.create(
                huesped=self.huesped,
                habitacion=otra_habitacion,
                fecha_entrada=reserva.fecha_entrada,
                fecha_salida=reserva.fecha_salida,
            )

    def test_habitacion_en_mantenimiento_no_se_puede_reservar(self):
        self.habitacion.estado = 'Mantenimiento'
        self.habitacion.save()

        with self.assertRaises(ValidationError):
            self.crear_reserva()

    def test_busqueda_por_fechas_permite_reservar_habitacion_ocupada_hoy_despues(self):
        Reserva.objects.create(
            huesped=self.huesped,
            habitacion=self.habitacion,
            fecha_entrada=self.fecha_entrada - timedelta(days=5),
            fecha_salida=self.fecha_entrada - timedelta(days=3),
            estado='Activa',
        )
        self.habitacion.estado = 'Ocupada'
        self.habitacion.save()

        disponibles = _habitaciones_disponibles_para_fechas(
            self.fecha_entrada,
            self.fecha_salida,
        )

        self.assertIn(self.habitacion, disponibles)

    def test_cliente_consulta_disponibilidad_para_sus_fechas(self):
        session = self.client.session
        session['cliente_id'] = self.huesped.pk
        session.save()

        response = self.client.get(
            reverse('cliente_portal'),
            {
                'fecha_entrada': self.fecha_entrada.isoformat(),
                'fecha_salida': self.fecha_salida.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(self.habitacion, response.context['habitaciones'])

    def test_cliente_no_ve_habitaciones_reservadas_en_sus_fechas(self):
        self.crear_reserva(estado='Confirmada')
        session = self.client.session
        session['cliente_id'] = self.huesped.pk
        session.save()

        response = self.client.get(
            reverse('cliente_portal'),
            {
                'fecha_entrada': self.fecha_entrada.isoformat(),
                'fecha_salida': self.fecha_salida.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.habitacion, response.context['habitaciones'])

    def test_pago_rechaza_valores_no_positivos_y_metodos_no_permitidos(self):
        reserva = self.crear_reserva()

        for valor, metodo in [
            ('0.00', 'Efectivo'),
            ('-100.00', 'Efectivo'),
            ('100.00', 'Criptomoneda'),
        ]:
            with self.subTest(valor=valor, metodo=metodo):
                with self.assertRaises(ValidationError):
                    Pago.objects.create(reserva=reserva, valor=valor, metodo=metodo)

        reserva_cancelada = self.crear_reserva(
            estado='Cancelada',
            fecha_entrada=self.fecha_salida + timedelta(days=1),
            fecha_salida=self.fecha_salida + timedelta(days=3),
        )
        with self.assertRaises(ValidationError):
            Pago.objects.create(reserva=reserva_cancelada, valor='100.00', metodo='Efectivo')

        self.assertEqual(Pago.objects.count(), 0)

    def test_factura_conserva_tarifas_historicas_si_cambia_el_catalogo(self):
        reserva = self.crear_reserva()
        servicio = Servicio.objects.create(
            nombre='Desayuno',
            descripcion='Desayuno para huésped',
            precio='25000.00',
        )
        ServicioReserva.objects.create(reserva=reserva, servicio=servicio, cantidad=2)

        self.habitacion.precio = '140000.00'
        self.habitacion.save()
        servicio.precio = '40000.00'
        servicio.save()

        usuario = User.objects.create_user(username='recepcion_factura', password='secure-test-password')
        grupo, _ = Group.objects.get_or_create(name='Recepcionista')
        usuario.groups.add(grupo)
        self.client.force_login(usuario)

        response = self.client.get(reverse('imprimir_factura_reserva', args=[reserva.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_habitacion'], 200000)
        self.assertEqual(response.context['servicios'][0]['precio_unitario'], 25000)
        self.assertEqual(response.context['servicios'][0]['subtotal'], 50000)

    def test_formulario_pago_rechaza_monto_invalido_y_metodo_desconocido(self):
        reserva = self.crear_reserva()
        usuario = User.objects.create_user(username='recepcion_pago', password='secure-test-password')
        grupo, _ = Group.objects.get_or_create(name='Recepcionista')
        usuario.groups.add(grupo)
        self.client.force_login(usuario)

        formulario = self.client.get(reverse('registrar_pago'))
        self.assertContains(formulario, 'Saldo: $200000')

        for valor, metodo in [
            ('-500', 'Efectivo'),
            ('200001', 'Efectivo'),
            ('500', 'Criptomoneda'),
        ]:
            with self.subTest(valor=valor, metodo=metodo):
                response = self.client.post(
                    reverse('registrar_pago'),
                    {'reserva': reserva.pk, 'valor': valor, 'metodo': metodo},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(Pago.objects.count(), 0)

    def test_formulario_pago_permite_cubrir_el_saldo_exactamente(self):
        reserva = self.crear_reserva()
        usuario = User.objects.create_user(username='recepcion_pago_completo', password='secure-test-password')
        grupo, _ = Group.objects.get_or_create(name='Recepcionista')
        usuario.groups.add(grupo)
        self.client.force_login(usuario)

        response = self.client.post(
            reverse('registrar_pago'),
            {'reserva': reserva.pk, 'valor': '200000.00', 'metodo': 'Efectivo'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Pago.objects.filter(reserva=reserva).get().valor, 200000)


class ReportesPeriodoTests(TestCase):
    def setUp(self):
        alojamiento = Alojamiento.objects.create(nombre='Hotel de reportes')
        tipo = TipoHabitacion.objects.create(nombre='Estándar')
        self.huesped = Huesped.objects.create(
            nombre='Carlos',
            apellido='Diaz',
            tipo_documento='CC',
            documento='REPORTE-1001',
            telefono='3000000001',
            correo='reporte@example.com',
            nacionalidad='Colombiana',
        )
        self.otro_huesped = Huesped.objects.create(
            nombre='Ana',
            apellido='Gomez',
            tipo_documento='CC',
            documento='REPORTE-1002',
            telefono='3000000002',
            correo='reporte2@example.com',
            nacionalidad='Colombiana',
        )
        usuario = User.objects.create_user(username='gerente_reportes', password='secure-test-password')
        grupo, _ = Group.objects.get_or_create(name='Gerente')
        usuario.groups.add(grupo)
        self.client.force_login(usuario)
        self.habitaciones = [
            Habitacion.objects.create(
                numero=str(201 + indice),
                alojamiento=alojamiento,
                tipo=tipo,
                capacidad=2,
                precio='100000.00',
            )
            for indice in range(4)
        ]
        self.servicio = Servicio.objects.create(
            nombre='Desayuno',
            descripcion='Desayuno de prueba',
            precio='20000.00',
        )
        self.fecha_inicio = timezone.localdate() + timedelta(days=30)
        self.fecha_fin = self.fecha_inicio + timedelta(days=7)

    def crear_reserva(self, habitacion, fecha_entrada, fecha_salida, cantidad_servicios, fecha_registro, huesped=None):
        reserva = Reserva.objects.create(
            huesped=huesped or self.huesped,
            habitacion=habitacion,
            fecha_entrada=fecha_entrada,
            fecha_salida=fecha_salida,
        )
        ServicioReserva.objects.create(
            reserva=reserva,
            servicio=self.servicio,
            cantidad=cantidad_servicios,
            fecha_registro=fecha_registro,
        )
        return reserva

    def test_reservas_y_servicios_usan_la_fecha_que_corresponde_a_cada_indicador(self):
        self.crear_reserva(
            self.habitaciones[0],
            self.fecha_inicio - timedelta(days=2),
            self.fecha_inicio + timedelta(days=2),
            2,
            self.fecha_inicio + timedelta(days=1),
        )
        self.crear_reserva(
            self.habitaciones[1],
            self.fecha_inicio + timedelta(days=3),
            self.fecha_inicio + timedelta(days=5),
            4,
            self.fecha_inicio + timedelta(days=3),
        )
        reserva_fuera_del_periodo = self.crear_reserva(
            self.habitaciones[2],
            self.fecha_fin + timedelta(days=1),
            self.fecha_fin + timedelta(days=3),
            7,
            self.fecha_fin + timedelta(days=1),
        )
        reserva_solo_servicio_en_periodo = self.crear_reserva(
            self.habitaciones[3],
            self.fecha_inicio - timedelta(days=4),
            self.fecha_inicio,
            9,
            self.fecha_inicio + timedelta(days=1),
            huesped=self.otro_huesped,
        )

        response = self.client.get(
            reverse('dashboard_reportes'),
            {
                'fecha_inicio': self.fecha_inicio.isoformat(),
                'fecha_fin': self.fecha_fin.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_reservas'], 2)
        self.assertEqual(response.context['total_servicios_vendidos'], 15)

        csv_response = self.client.get(
            reverse('dashboard_reportes'),
            {
                'fecha_inicio': self.fecha_inicio.isoformat(),
                'fecha_fin': self.fecha_fin.isoformat(),
                'export': 'csv',
            },
        )
        csv_text = csv_response.content.decode('utf-8-sig')
        servicios_csv = csv_text.split('Servicios registrados', 1)[1].split(
            'Reservas con estancia en el periodo', 1,
        )[0]
        reservas_csv = csv_text.split('Reservas con estancia en el periodo', 1)[1].replace('\r\n', '\n')

        self.assertIn('Servicios vendidos (unidades),15', csv_text)
        self.assertIn(f',{reserva_solo_servicio_en_periodo.pk},', servicios_csv)
        self.assertNotIn(f',{reserva_fuera_del_periodo.pk},', servicios_csv)
        self.assertNotIn(f'\n{reserva_solo_servicio_en_periodo.pk},', reservas_csv)
