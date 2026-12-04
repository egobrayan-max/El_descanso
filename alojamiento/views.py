
from django.contrib import messages
from django.contrib.messages import get_messages
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.http import HttpResponse
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
import csv
import re
from .models import Huesped, Habitacion, Reserva, Alojamiento, Pago, ServicioReserva, Servicio, ProductoLocal, TipoHabitacion
from django.shortcuts import render, redirect, get_object_or_404
from django.db import transaction
from django.db.models import Count, DecimalField, Exists, ExpressionWrapper, F, OuterRef, Sum
from django.db.models.functions import TruncMonth
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.password_validation import validate_password
from django.shortcuts import render
from .models import Alojamiento, Habitacion, Huesped, Reserva, Pago, Servicio, ProductoLocal
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import make_password
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.core import signing
from django.template.loader import render_to_string
from .models import ContenidoInicio


def _usuario_tiene_rol(user, roles_permitidos):
    return user.is_superuser or user.groups.filter(name__in=roles_permitidos).exists()


def _nombre_valido(valor):
    return bool(re.fullmatch(r"[^\W\d_]+(?:[ '\-][^\W\d_]+)*", valor, flags=re.UNICODE))


def _numero_valido(valor):
    return valor.isdigit()


def _actualizar_saldos_reservas(reservas):
    reservas = list(reservas)
    if not reservas:
        return

    reserva_ids = [reserva.pk for reserva in reservas]
    servicios_por_reserva = ServicioReserva.objects.filter(
        reserva_id__in=reserva_ids,
    ).values('reserva_id').annotate(
        total=Sum(ExpressionWrapper(
            F('precio_unitario') * F('cantidad'),
            output_field=DecimalField(max_digits=22, decimal_places=2),
        )),
    )
    pagos_por_reserva = Pago.objects.filter(
        reserva_id__in=reserva_ids,
    ).values('reserva_id').annotate(total=Sum('valor'))
    totales_servicios = {item['reserva_id']: item['total'] for item in servicios_por_reserva}
    totales_pagos = {item['reserva_id']: item['total'] for item in pagos_por_reserva}

    for reserva in reservas:
        noches = (reserva.fecha_salida - reserva.fecha_entrada).days
        total_habitacion = reserva.tarifa_noche * noches
        total_servicios = totales_servicios.get(reserva.pk) or Decimal('0.00')
        total_pagado = totales_pagos.get(reserva.pk) or Decimal('0.00')
        reserva.saldo_pendiente = total_habitacion + total_servicios - total_pagado


@transaction.atomic
def _crear_pago_con_saldo(reserva_id, valor, metodo):
    reserva = Reserva.objects.select_for_update().get(pk=reserva_id)
    _actualizar_saldos_reservas([reserva])

    if reserva.estado == 'Cancelada':
        raise ValidationError('No se pueden registrar pagos para una reserva cancelada.')
    if reserva.saldo_pendiente <= 0:
        raise ValidationError('La reserva no tiene saldo pendiente por pagar.')
    if valor > reserva.saldo_pendiente:
        raise ValidationError(
            f'El pago no puede superar el saldo pendiente de ${reserva.saldo_pendiente:,.2f} COP.'
        )

    return Pago.objects.create(reserva=reserva, valor=valor, metodo=metodo)


def _habitaciones_disponibles_para_fechas(fecha_entrada, fecha_salida):
    if not fecha_entrada or not fecha_salida or fecha_entrada >= fecha_salida:
        return Habitacion.objects.none()

    reservas_que_bloquean = Reserva.objects.filter(
        habitacion_id=OuterRef('pk'),
        estado__in=['Pendiente', 'Confirmada', 'Activa'],
        fecha_entrada__lt=fecha_salida,
        fecha_salida__gt=fecha_entrada,
    )
    return (
        Habitacion.objects.exclude(estado='Mantenimiento')
        .annotate(tiene_reserva=Exists(reservas_que_bloquean))
        .filter(tiene_reserva=False)
        .select_related('tipo', 'alojamiento')
    )


@login_required
def confirmar_reserva_recepcion(request, reserva_id):
    """Confirmar la reserva para dejarla lista para Check-in"""
    destino = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
    if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        destino = reverse('panel_admin')

    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para confirmar reservas.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para confirmar reserva.')
        return redirect(destino)

    reserva = get_object_or_404(Reserva, pk=reserva_id)
    
    if reserva.estado == 'Cancelada':
        messages.error(request, f'La Reserva #{reserva.pk} está cancelada y no se puede confirmar.')
        return redirect(destino)

    if reserva.estado == 'Finalizada':
        messages.error(request, f'La Reserva #{reserva.pk} ya está finalizada.')
        return redirect(destino)

    if reserva.estado in ['Confirmada', 'Activa']:
        messages.info(request, f'La Reserva #{reserva.pk} ya fue confirmada previamente.')
        return redirect(destino)

    Reserva.objects.filter(pk=reserva.pk).update(estado='Confirmada')

    messages.success(request, f'¡Reserva #{reserva.pk} confirmada! Lista para registrar Check-in.')
    return redirect(destino)


@login_required
def editar_reserva_completa(request, reserva_id):
    """Permite editar todos los datos del cliente y la habitación asignada"""
    destino = f"{reverse('panel_admin')}#tab-reservas"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para editar reservas.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para editar reservas.')
        return redirect(destino)

    reserva = get_object_or_404(Reserva, pk=reserva_id)
    
    if request.method == 'POST':
        # 1. Actualizar Datos del Huésped / Cliente
        huesped = reserva.huesped
        huesped.nombre = request.POST.get('nombre', huesped.nombre).strip()
        huesped.apellido = request.POST.get('apellido', huesped.apellido).strip()
        huesped.tipo_documento = request.POST.get('tipo_documento', huesped.tipo_documento).strip()
        huesped.documento = request.POST.get('documento', huesped.documento).strip()
        huesped.telefono = request.POST.get('telefono', huesped.telefono).strip()
        huesped.correo = request.POST.get('correo', huesped.correo).strip()
        huesped.nacionalidad = request.POST.get('nacionalidad', huesped.nacionalidad).strip()
        huesped.save()

        # 2. Actualizar Habitación Asignada
        nueva_hab_id = request.POST.get('habitacion')
        if nueva_hab_id:
            nueva_habitacion = get_object_or_404(Habitacion, pk=nueva_hab_id)
            reserva.habitacion = nueva_habitacion

        # 3. Actualizar Fechas
        f_in = request.POST.get('fecha_entrada')
        f_out = request.POST.get('fecha_salida')
        if f_in and f_out:
            reserva.fecha_entrada = f_in
            reserva.fecha_salida = f_out

        reserva.save()
        messages.success(request, f'¡Datos de la reserva y del huésped "{huesped.nombre_completo}" actualizados correctamente!')

    return redirect(destino)

@login_required
def inicio(request):
    """Vista principal del Dashboard Administrativo"""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado al panel administrativo.')
        return redirect('inicio')

    # 1. Contadores dinámicos
    total_alojamientos = Alojamiento.objects.count()
    total_habitaciones = Habitacion.objects.count()
    total_huespedes = Huesped.objects.count()
    total_reservas = Reserva.objects.count()
    fecha_hoy = timezone.localdate()
    llegadas_hoy = Reserva.objects.filter(
        fecha_entrada=fecha_hoy,
        estado__in=['Pendiente', 'Confirmada'],
    ).count()
    salidas_hoy = Reserva.objects.filter(
        fecha_salida=fecha_hoy,
        estado='Activa',
    ).count()
    habitaciones_disponibles = Habitacion.objects.filter(estado='Disponible').count()
    habitaciones_ocupadas = Habitacion.objects.filter(estado='Ocupada').count()
    reservas_pendientes = Reserva.objects.filter(estado='Pendiente').count()
    habitaciones_mantenimiento = Habitacion.objects.filter(estado='Mantenimiento').count()
    proximas_llegadas = Reserva.objects.filter(
        fecha_entrada__gte=fecha_hoy,
        estado__in=['Pendiente', 'Confirmada'],
    ).select_related('huesped', 'habitacion').order_by('fecha_entrada', 'pk')[:5]

    meses_consultados = []
    for desplazamiento in range(5, -1, -1):
        numero_mes = fecha_hoy.month - desplazamiento
        anio = fecha_hoy.year
        while numero_mes < 1:
            numero_mes += 12
            anio -= 1
        meses_consultados.append((anio, numero_mes))

    inicio_periodo = date(meses_consultados[0][0], meses_consultados[0][1], 1)
    if fecha_hoy.month == 12:
        fin_periodo = date(fecha_hoy.year + 1, 1, 1)
    else:
        fin_periodo = date(fecha_hoy.year, fecha_hoy.month + 1, 1)

    pagos_mensuales = Pago.objects.filter(
        fecha__gte=inicio_periodo,
        fecha__lt=fin_periodo,
    ).annotate(mes=TruncMonth('fecha')).values('mes').annotate(total=Sum('valor'))
    totales_por_mes = {
        (pago['mes'].year, pago['mes'].month): pago['total']
        for pago in pagos_mensuales
    }
    nombres_meses = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
    ingresos_por_mes = [
        {
            'etiqueta': nombres_meses[numero_mes - 1],
            'total': totales_por_mes.get((anio, numero_mes), 0),
        }
        for anio, numero_mes in meses_consultados
    ]
    maximo_ingresos_mes = max((float(mes['total']) for mes in ingresos_por_mes), default=0)
    hay_ingresos_mensuales = maximo_ingresos_mes > 0
    for mes in ingresos_por_mes:
        mes['porcentaje'] = round(float(mes['total']) / maximo_ingresos_mes * 100, 1) if maximo_ingresos_mes else 0

    # 2. Consultas de módulos
    habitaciones = Habitacion.objects.select_related('tipo', 'alojamiento').all()
    huespedes = Huesped.objects.all().order_by('-pk')[:10]
    huespedes_todos = Huesped.objects.all().order_by('nombre', 'apellido')
    reservas = Reserva.objects.select_related('huesped', 'habitacion').all().order_by('-pk')[:10]
    reservas_todas = Reserva.objects.select_related('huesped', 'habitacion').all().order_by('-pk')
    _actualizar_saldos_reservas(reservas_todas)
    pagos = Pago.objects.select_related('reserva__huesped').all().order_by('-pk')[:10]
    servicios = Servicio.objects.all()
    productos_restaurante = ProductoLocal.objects.filter(categoria='Restaurante').order_by('nombre')
    productos_bar = ProductoLocal.objects.filter(categoria='Bar').order_by('nombre')
    alojamientos = Alojamiento.objects.all()
    habitaciones_todas = Habitacion.objects.select_related('tipo', 'alojamiento').all()

    total_ingresos = Pago.objects.aggregate(total=Sum('valor'))['total'] or 0
    total_servicios = ServicioReserva.objects.aggregate(total=Sum('cantidad'))['total'] or 0

    # 3. Traer todos los usuarios registradas con sus roles/grupos (AQUÍ ESTABA EL DETALLE)
    usuarios_staff = (
        User.objects.prefetch_related('groups').all().order_by('-date_joined')
        if request.user.is_superuser else User.objects.none()
    )

    # 4. Cálculo de ocupación
    porcentaje_ocupacion = 0
    porcentaje_mantenimiento = 0
    if total_habitaciones > 0:
        porcentaje_ocupacion = round((habitaciones_ocupadas / total_habitaciones) * 100, 1)
        porcentaje_mantenimiento = round((habitaciones_mantenimiento / total_habitaciones) * 100, 1)

    contexto = {
        'total_alojamientos': total_alojamientos,
        'total_habitaciones': total_habitaciones,
        'total_huespedes': total_huespedes,
        'total_reservas': total_reservas,
        'fecha_hoy': fecha_hoy,
        'llegadas_hoy': llegadas_hoy,
        'salidas_hoy': salidas_hoy,
        'habitaciones_ocupadas': habitaciones_ocupadas,
        'habitaciones_disponibles': habitaciones_disponibles,
        'reservas_pendientes': reservas_pendientes,
        'habitaciones_mantenimiento': habitaciones_mantenimiento,
        'porcentaje_mantenimiento': porcentaje_mantenimiento,
        'proximas_llegadas': proximas_llegadas,
        'ingresos_por_mes': ingresos_por_mes,
        'hay_ingresos_mensuales': hay_ingresos_mensuales,
        'porcentaje_ocupacion': porcentaje_ocupacion,
        'habitaciones': habitaciones,
        'huespedes': huespedes,
        'huespedes_todos': huespedes_todos,
        'reservas': reservas,
        'reservas_todas': reservas_todas,
        'tipos_habitacion': TipoHabitacion.objects.all(),
        'estados_habitacion': Habitacion.ESTADOS,
        'pagos': pagos,
        'servicios': servicios,
        'productos_restaurante': productos_restaurante,
        'productos_bar': productos_bar,
        'alojamientos': alojamientos,
        'habitaciones_todas': habitaciones_todas,
        'total_ingresos': total_ingresos,
        'total_servicios': total_servicios,
        'usuarios_staff': usuarios_staff,  # <-- Carga los usuarios en la plantilla principal
        'tipos_documento': Huesped.TIPOS_DOCUMENTO,
        'nacionalidades': Huesped.NACIONALIDADES,
        'can_manage_operations': _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']),
    }
    return render(request, 'inicio.html', contexto)


@login_required
def gestionar_alojamiento(request):
    destino = f"{reverse('panel_admin')}#tab-alojamientos"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden gestionar alojamientos.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para gestionar alojamientos.')
        return redirect(destino)

    accion = request.POST.get('accion')
    if accion == 'eliminar':
        alojamiento = get_object_or_404(Alojamiento, pk=request.POST.get('alojamiento_id'))
        if Habitacion.objects.filter(alojamiento=alojamiento).exists():
            messages.error(request, 'No se puede eliminar este alojamiento mientras tenga habitaciones asociadas.')
        else:
            alojamiento.delete()
            messages.success(request, 'Alojamiento eliminado correctamente.')
        return redirect(destino)

    if accion not in ['crear', 'editar']:
        messages.error(request, 'La acción solicitada no es válida.')
        return redirect(destino)

    if accion == 'editar':
        alojamiento = get_object_or_404(Alojamiento, pk=request.POST.get('alojamiento_id'))
    else:
        alojamiento = Alojamiento()

    alojamiento.nombre = request.POST.get('nombre', '').strip()
    try:
        alojamiento.full_clean()
        alojamiento.save()
    except ValidationError as error:
        for mensaje in error.messages:
            messages.error(request, mensaje)
    else:
        mensaje = 'Alojamiento creado correctamente.' if accion == 'crear' else 'Alojamiento actualizado correctamente.'
        messages.success(request, mensaje)

    return redirect(destino)


@login_required
def gestionar_habitacion(request):
    destino = f"{reverse('panel_admin')}#tab-habitaciones"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden gestionar habitaciones.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para gestionar habitaciones.')
        return redirect(destino)

    accion = request.POST.get('accion')
    if accion == 'eliminar':
        habitacion = get_object_or_404(Habitacion, pk=request.POST.get('habitacion_id'))
        if Reserva.objects.filter(habitacion=habitacion).exists():
            messages.error(request, 'No se puede eliminar esta habitación porque tiene reservas asociadas.')
        else:
            imagen_habitacion = habitacion.imagen
            habitacion.delete()
            if imagen_habitacion:
                imagen_habitacion.delete(save=False)
            messages.success(request, 'Habitación eliminada correctamente.')
        return redirect(destino)

    if accion not in ['crear', 'editar']:
        messages.error(request, 'La acción solicitada no es válida.')
        return redirect(destino)

    if accion == 'editar':
        habitacion = get_object_or_404(Habitacion, pk=request.POST.get('habitacion_id'))
        imagen_anterior = habitacion.imagen
    else:
        habitacion = Habitacion()
        imagen_anterior = None

    imagen_subida = request.FILES.get('imagen')
    if imagen_subida and imagen_subida.size > 5 * 1024 * 1024:
        messages.error(request, 'La imagen no puede superar los 5 MB.')
        return redirect(destino)

    numero = request.POST.get('numero', '').strip()
    try:
        capacidad = int(request.POST.get('capacidad', ''))
        precio = Decimal(request.POST.get('precio', ''))
    except (InvalidOperation, ValueError):
        messages.error(request, 'Ingresa una capacidad y un precio válidos.')
        return redirect(destino)

    estado = request.POST.get('estado', '')
    if capacidad < 1:
        messages.error(request, 'La capacidad debe ser de al menos una persona.')
        return redirect(destino)
    if not precio.is_finite():
        messages.error(request, 'Ingresa un precio válido para la habitación.')
        return redirect(destino)
    if precio < 0:
        messages.error(request, 'El precio por noche no puede ser negativo.')
        return redirect(destino)
    if estado not in dict(Habitacion.ESTADOS):
        messages.error(request, 'Selecciona un estado válido para la habitación.')
        return redirect(destino)

    try:
        Habitacion._meta.get_field('numero').clean(numero, habitacion)
        Habitacion._meta.get_field('capacidad').clean(capacidad, habitacion)
        Habitacion._meta.get_field('precio').clean(precio, habitacion)
    except ValidationError as error:
        for mensaje in error.messages:
            messages.error(request, mensaje)
        return redirect(destino)

    alojamiento = get_object_or_404(Alojamiento, pk=request.POST.get('alojamiento'))

    tipo_id = request.POST.get('tipo', '')
    if tipo_id == 'nuevo':
        tipo_nombre = request.POST.get('tipo_nuevo', '').strip()
        if not tipo_nombre:
            messages.error(request, 'Escribe el nombre del nuevo tipo de habitación.')
            return redirect(destino)
        if len(tipo_nombre) > 100:
            messages.error(request, 'El tipo de habitación no puede superar los 100 caracteres.')
            return redirect(destino)
        tipo, _ = TipoHabitacion.objects.get_or_create(nombre=tipo_nombre)
    else:
        tipo = get_object_or_404(TipoHabitacion, pk=tipo_id)

    habitacion.numero = numero
    habitacion.alojamiento = alojamiento
    habitacion.tipo = tipo
    habitacion.capacidad = capacidad
    habitacion.precio = precio
    habitacion.estado = estado
    habitacion.descripcion = request.POST.get('descripcion', '').strip()
    if imagen_subida:
        habitacion.imagen = imagen_subida

    try:
        habitacion.full_clean()
        habitacion.save()
    except ValidationError as error:
        for mensaje in error.messages:
            messages.error(request, mensaje)
    else:
        if imagen_subida and imagen_anterior:
            imagen_anterior.delete(save=False)
        mensaje = 'Habitación creada correctamente.' if accion == 'crear' else 'Habitación actualizada correctamente.'
        messages.success(request, mensaje)

    return redirect(destino)


@login_required
def gestionar_usuarios(request):
    """Permite registrar colaboradores y asignarles un rol (CU-03)"""
    # Validación estricta: Solo superusuarios o Administradores
    if not request.user.is_superuser:
        messages.error(request, 'Acceso denegado. Módulo exclusivo para Administradores.')
        return redirect('panel_admin')

    if request.method == 'POST':
        nombre_usuario = request.POST.get('username', '').strip()
        correo = request.POST.get('email', '').strip()
        primer_nombre = request.POST.get('first_name', '').strip()
        apellido = request.POST.get('last_name', '').strip()
        password = request.POST.get('password', '').strip()
        rol_nombre = request.POST.get('rol', '').strip()

        if nombre_usuario and password and rol_nombre in {'Recepcionista', 'Secretaria', 'Gerente', 'Administrador'}:
            if User.objects.filter(username=nombre_usuario).exists():
                messages.error(request, f'El nombre de usuario "{nombre_usuario}" ya existe.')
            else:
                nuevo_usuario = User.objects.create_user(
                    username=nombre_usuario,
                    email=correo,
                    first_name=primer_nombre,
                    last_name=apellido,
                    password=password
                )
                grupo_obj, _ = Group.objects.get_or_create(name=rol_nombre)
                nuevo_usuario.groups.add(grupo_obj)

                if rol_nombre in ['Administrador', 'Gerente']:
                    nuevo_usuario.is_staff = True

                nuevo_usuario.save()
                messages.success(request, f'¡Colaborador "{nombre_usuario}" registrado con el rol de {rol_nombre}!')
                return redirect(f"{reverse('panel_admin')}#tab-usuarios")
        else:
            messages.error(request, 'Por favor completa todos los campos requeridos.')

    return redirect(f"{reverse('panel_admin')}#tab-usuarios")


@login_required
def editar_rol_usuario(request, usuario_id):
    """Permite únicamente al Administrador modificar el rol de un colaborador"""
    if not request.user.is_superuser:
        messages.error(request, "Acceso denegado. Solo el Administrador puede editar roles de usuario.")
        return redirect('panel_admin')

    if request.method == 'POST':
        usuario_obj = get_object_or_404(User, pk=usuario_id)
        nuevo_rol = request.POST.get('rol', '').strip()

        if nuevo_rol:
            # Limpiar roles/grupos anteriores
            usuario_obj.groups.clear()
            
            # Asignar el nuevo rol/grupo
            grupo_obj, _ = Group.objects.get_or_create(name=nuevo_rol)
            usuario_obj.groups.add(grupo_obj)

            # Asignar is_staff si aplica
            if nuevo_rol in ['Administrador', 'Gerente']:
                usuario_obj.is_staff = True
            else:
                usuario_obj.is_staff = False
            
            usuario_obj.save()
            messages.success(request, f'¡Rol de "{usuario_obj.username}" actualizado a {nuevo_rol} exitosamente!')
        else:
            messages.error(request, 'Debe seleccionar un rol válido.')

    return redirect(f"{reverse('panel_admin')}#tab-usuarios")

@login_required
def editar_usuario_completo(request, usuario_id):
    destino = f"{reverse('panel_admin')}#tab-usuarios"
    if not request.user.is_superuser:
        messages.error(request, 'Acceso denegado. Solo el superusuario puede editar colaboradores.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'MÃ©todo no permitido para editar usuarios.')
        return redirect(destino)

    usuario_obj = get_object_or_404(User, pk=usuario_id, is_superuser=False)
    nombre_usuario = request.POST.get('username', '').strip()
    nuevo_rol = request.POST.get('rol', '').strip()
    estado_activo = request.POST.get('is_active', '')
    password = request.POST.get('password', '')
    confirmar_password = request.POST.get('password_confirmation', '')
    roles_permitidos = {'Recepcionista', 'Secretaria', 'Gerente', 'Administrador'}

    if not nombre_usuario or nuevo_rol not in roles_permitidos or estado_activo not in {'1', '0'}:
        messages.error(request, 'Revisa el usuario, el rol y el estado seleccionado.')
        return redirect(destino)

    usuario_obj.username = nombre_usuario
    usuario_obj.first_name = request.POST.get('first_name', '').strip()
    usuario_obj.last_name = request.POST.get('last_name', '').strip()
    usuario_obj.email = request.POST.get('email', '').strip()
    usuario_obj.is_active = estado_activo == '1'
    usuario_obj.is_staff = nuevo_rol in {'Administrador', 'Gerente'}

    if password or confirmar_password:
        if password != confirmar_password:
            messages.error(request, 'Las contraseÃ±as nuevas no coinciden.')
            return redirect(destino)
        try:
            validate_password(password, user=usuario_obj)
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
            return redirect(destino)
        usuario_obj.set_password(password)

    try:
        usuario_obj.full_clean(exclude=['password'])
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        return redirect(destino)

    usuario_obj.save()
    grupo_obj, _ = Group.objects.get_or_create(name=nuevo_rol)
    usuario_obj.groups.set([grupo_obj])
    messages.success(request, f'Los datos de "{usuario_obj.username}" se actualizaron correctamente.')
    return redirect(destino)

@login_required
def gestionar_huespedes(request):
    """Elimina huéspedes sin reservas o envía comunicaciones por correo."""
    destino = f"{reverse('panel_admin')}#tab-huespedes"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden gestionar huéspedes.')
        return redirect(destino)
    if request.method != 'POST':
        return redirect(destino)

    accion = request.POST.get('accion')
    if accion == 'eliminar':
        huesped = get_object_or_404(Huesped, pk=request.POST.get('huesped_id'))
        if Reserva.objects.filter(huesped=huesped).exists():
            messages.error(request, 'No se puede eliminar este huésped porque tiene reservas asociadas. Conserva el historial del hotel.')
        else:
            huesped.delete()
            messages.success(request, 'Huésped eliminado correctamente.')
        return redirect(destino)

    if accion == 'enviar_correo':
        asunto = request.POST.get('asunto', '').strip()
        mensaje = request.POST.get('mensaje', '').strip()
        destinatario_id = request.POST.get('destinatario_id', '').strip()
        if not asunto or not mensaje:
            messages.error(request, 'Escribe el asunto y el mensaje antes de enviar.')
            return redirect(destino)
        if destinatario_id == 'todos':
            bcc = list(Huesped.objects.exclude(correo='').values_list('correo', flat=True))
            to = [settings.DEFAULT_FROM_EMAIL]
        else:
            huesped = get_object_or_404(Huesped, pk=destinatario_id)
            to = [huesped.correo]
            bcc = []
        if not bcc and destinatario_id == 'todos':
            messages.error(request, 'No hay correos registrados para enviar el mensaje.')
            return redirect(destino)
        try:
            if settings.EMAIL_BACKEND.endswith('console.EmailBackend'):
                raise RuntimeError('El correo está en modo consola; falta configurar SMTP.')
            correo = EmailMultiAlternatives(
                subject=asunto,
                body=mensaje,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=to,
                bcc=bcc,
            )
            correo.send(fail_silently=False)
            cantidad = len(bcc) if destinatario_id == 'todos' else 1
            messages.success(request, f'Mensaje enviado correctamente a {cantidad} huésped(es).')
        except Exception:
            import logging
            logging.getLogger(__name__).exception('No se pudo enviar comunicación a huéspedes')
            messages.error(request, 'No se pudo enviar el mensaje. Revisa la configuración SMTP.')
        return redirect(destino)

    messages.error(request, 'La acción solicitada no es válida.')
    return redirect(destino)


@login_required
def registrar_huesped(request):
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para registrar huéspedes.')
        return redirect('panel_admin')

    datos = request.POST if request.method == 'POST' else {}
    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        apellido = request.POST.get('apellido', '').strip()
        tipo_documento = request.POST.get('tipo_documento', '').strip()
        documento = request.POST.get('documento', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        correo = request.POST.get('correo', '').strip()
        nacionalidad = request.POST.get('nacionalidad', '').strip()
        tipos_documento_validos = dict(Huesped.TIPOS_DOCUMENTO)
        nacionalidades_validas = dict(Huesped.NACIONALIDADES)

        if not all([nombre, apellido, tipo_documento, documento, telefono, correo, nacionalidad]):
            messages.error(request, 'Completa todos los campos para registrar al huésped.')
        elif not _nombre_valido(nombre) or not _nombre_valido(apellido):
            messages.error(request, 'Los nombres y apellidos solo deben contener letras y espacios.')
        elif not _numero_valido(documento) or not _numero_valido(telefono):
            messages.error(request, 'El documento y el teléfono solo deben contener números.')
        elif tipo_documento not in tipos_documento_validos:
            messages.error(request, 'Selecciona un tipo de documento válido.')
        elif nacionalidad not in nacionalidades_validas:
            messages.error(request, 'Selecciona una nacionalidad válida.')
        elif Huesped.objects.filter(documento=documento).exists():
            messages.error(request, 'Ya existe un huésped con ese número de documento.')
        elif Huesped.objects.filter(correo__iexact=correo).exists():
            messages.error(request, 'Ya existe un huésped registrado con ese correo electrónico.')
        else:
            huesped = Huesped.objects.create(
                nombre=nombre,
                apellido=apellido,
                tipo_documento=tipo_documento,
                documento=documento,
                telefono=telefono,
                correo=correo,
                nacionalidad=nacionalidad,
            )
            try:
                _enviar_correo_bienvenida(request, huesped)
                messages.success(request, 'Correo de bienvenida enviado correctamente.')
            except Exception:
                import logging
                logging.getLogger(__name__).exception('No se pudo enviar el correo de bienvenida')
                messages.warning(request, 'El huésped fue registrado, pero no se pudo enviar el correo. Configura el servidor SMTP del hotel.')
            messages.success(request, f'¡Huésped {nombre} {apellido} registrado correctamente!')
            return redirect(f"{reverse('panel_admin')}#tab-huespedes")

    contexto = {
        'datos': datos,
        'tipos_documento': Huesped.TIPOS_DOCUMENTO,
        'nacionalidades': Huesped.NACIONALIDADES,
    }
    return render(request, 'registrar_huesped.html', contexto)


# ... (crear reservas por habitaciones y huespedes )

@login_required
def crear_reserva(request):
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para crear reservas.')
        return redirect('panel_admin')

    mostrar_mensaje_reserva = request.session.pop('mostrar_mensaje_reserva', False)
    if request.method == 'GET' and not mostrar_mensaje_reserva:
        # No conservar avisos de una operación anterior al abrir el formulario.
        list(get_messages(request))

    huespedes = Huesped.objects.all()
    ultima_reserva_creada = request.session.pop('ultima_reserva_creada', None)
    datos_fechas = request.POST if request.method == 'POST' else request.GET
    fecha_entrada = parse_date(datos_fechas.get('fecha_entrada', ''))
    fecha_salida = parse_date(datos_fechas.get('fecha_salida', ''))
    hoy = timezone.localdate()
    disponibilidad_consultada = bool(
        datos_fechas.get('fecha_entrada') and datos_fechas.get('fecha_salida')
    )
    rango_fechas_valido = bool(
        fecha_entrada and fecha_salida
        and fecha_entrada >= hoy
        and fecha_salida > fecha_entrada
    )
    habitaciones = (
        _habitaciones_disponibles_para_fechas(fecha_entrada, fecha_salida)
        if rango_fechas_valido
        else Habitacion.objects.none()
    )

    if request.method == 'POST':
        destino_post = (
            f"{reverse('panel_admin')}#tab-reservas"
            if request.POST.get('origen') == 'panel'
            else reverse('crear_reserva')
        )
        huesped_id = request.POST.get('huesped')
        habitacion_id = request.POST.get('habitacion')
        fecha_entrada_str = request.POST.get('fecha_entrada')
        fecha_salida_str = request.POST.get('fecha_salida')

        if huesped_id and habitacion_id and fecha_entrada_str and fecha_salida_str:
            try:
                # registra fecha
                fecha_entrada = parse_date(fecha_entrada_str)
                fecha_salida = parse_date(fecha_salida_str)
                if not fecha_entrada or not fecha_salida:
                    raise ValidationError('Selecciona fechas de entrada y salida validas.')

                huesped = Huesped.objects.get(pk=huesped_id)
                habitacion = Habitacion.objects.get(pk=habitacion_id)

                # creamos reserva
                reserva = Reserva(
                    huesped=huesped,
                    habitacion=habitacion,
                    fecha_entrada=fecha_entrada,
                    fecha_salida=fecha_salida
                )
                
                # cancela si la fecha de registro es invalida
                reserva.save()

                request.session['ultima_reserva_creada'] = {
                    'id': reserva.pk,
                    'huesped': huesped.nombre_completo,
                    'habitacion': habitacion.numero,
                    'fecha_entrada': fecha_entrada.strftime('%d/%m/%Y'),
                    'fecha_salida': fecha_salida.strftime('%d/%m/%Y'),
                }

                messages.success(request, f'Reserva creada correctamente (ID #{reserva.pk}).')
                return redirect(destino_post)

            except ValidationError as e:
                # manda error si la fecha no es valida
                for field, errors in e.message_dict.items() if hasattr(e, 'message_dict') else [('error', e.messages)]:
                    for error in errors:
                        messages.error(request, error)
            except Exception:
                messages.error(request, 'No se pudo crear la reserva. Verifica los datos y la disponibilidad.')
        else:
            messages.error(request, 'Por favor completa todos los campos obligatorios.')

        # Evita que al recargar el navegador vuelva a enviar el formulario POST.
        request.session['mostrar_mensaje_reserva'] = True
        return redirect(destino_post)

    contexto = {
        'huespedes': huespedes,
        'habitaciones': habitaciones,
        'ultima_reserva_creada': ultima_reserva_creada,
        'fecha_entrada': fecha_entrada,
        'fecha_salida': fecha_salida,
        'hoy': hoy,
        'disponibilidad_consultada': disponibilidad_consultada,
        'rango_fechas_valido': rango_fechas_valido,
        'habitaciones_disponibles_count': habitaciones.count(),
    }
    return render(request, 'crear_reserva.html', contexto)

@login_required
def recepcion_dashboard(request):
    """Muestra el listado general de reservas para gestionar Check-in y Check-out"""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado al módulo de recepción.')
        return redirect('panel_admin')

    reservas = Reserva.objects.select_related('huesped', 'habitacion').all().order_by('-pk')
    
    contexto = {
        'reservas': reservas
    }
    return render(request, 'recepcion_dashboard.html', contexto)


@login_required
def registrar_checkin(request, reserva_id):
    """Procesa el Check-in y cambia el estado de la habitación a Ocupada"""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para registrar check-in.')
        return redirect('panel_admin')

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para registrar check-in.')
        return redirect('recepcion_dashboard')

    reserva = get_object_or_404(Reserva, pk=reserva_id)

    if reserva.estado == 'Cancelada':
        messages.error(request, f'No es posible hacer Check-in: la Reserva #{reserva.pk} está cancelada.')
        return redirect('recepcion_dashboard')

    if reserva.estado == 'Finalizada':
        messages.error(request, f'No es posible hacer Check-in: la Reserva #{reserva.pk} ya finalizó.')
        return redirect('recepcion_dashboard')

    if reserva.estado == 'Activa':
        messages.info(request, f'La Reserva #{reserva.pk} ya tiene Check-in activo.')
        return redirect('recepcion_dashboard')

    if reserva.estado != 'Confirmada':
        messages.error(request, f'Primero debes confirmar la Reserva #{reserva.pk} antes del Check-in.')
        return redirect('recepcion_dashboard')
    
    # Actualiza el estado de la habitación
    habitacion = reserva.habitacion
    habitacion.estado = 'Ocupada'
    habitacion.save()

    Reserva.objects.filter(pk=reserva.pk).update(estado='Activa')

    messages.success(request, f'Check-in completado para Reserva #{reserva.pk}. La Habitación {habitacion.numero} ahora está OCUPADA.')
    return redirect('recepcion_dashboard')


@login_required
def registrar_checkout(request, reserva_id):
    """Procesa el Check-out y libera la habitación poniéndola Disponible"""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para registrar check-out.')
        return redirect('panel_admin')

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para registrar check-out.')
        return redirect('recepcion_dashboard')

    reserva = get_object_or_404(Reserva, pk=reserva_id)

    if reserva.estado == 'Cancelada':
        messages.error(request, f'No es posible hacer Check-out: la Reserva #{reserva.pk} está cancelada.')
        return redirect('recepcion_dashboard')

    if reserva.estado == 'Finalizada':
        messages.info(request, f'La Reserva #{reserva.pk} ya finalizó anteriormente.')
        return redirect('recepcion_dashboard')

    if reserva.estado != 'Activa':
        messages.error(request, f'Solo puedes hacer Check-out de reservas activas. Estado actual: {reserva.estado}.')
        return redirect('recepcion_dashboard')
    
    # Libera la habitación
    habitacion = reserva.habitacion
    habitacion.estado = 'Disponible'
    habitacion.save()

    Reserva.objects.filter(pk=reserva.pk).update(estado='Finalizada')

    messages.success(request, f'Check-out completado para Reserva #{reserva.pk}. La Habitación {habitacion.numero} ha sido LIBERADA.')
    return redirect('recepcion_dashboard')

@login_required
def registrar_pago(request):
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para registrar pagos.')
        return redirect('panel_admin')

    reservas = list(
        Reserva.objects.select_related('huesped', 'habitacion').order_by('-pk')
    )
    _actualizar_saldos_reservas(reservas)
    contexto_pago = {}

    if request.method == 'POST':
        reserva_id = request.POST.get('reserva', '').strip()
        valor = request.POST.get('valor', '').strip()
        metodo = request.POST.get('metodo', '').strip()
        contexto_pago = {
            'reserva_seleccionada': reserva_id,
            'valor_ingresado': valor,
            'metodo_seleccionado': metodo,
        }

        if reserva_id and valor and metodo:
            try:
                valor = Decimal(valor)
                if not valor.is_finite() or valor <= 0:
                    raise ValidationError('El valor del pago debe ser un monto positivo y válido.')
                pago = _crear_pago_con_saldo(reserva_id, valor, metodo)
                reserva = pago.reserva
            except (Reserva.DoesNotExist, ValueError, TypeError):
                messages.error(request, 'Selecciona una reserva válida para registrar el pago.')
                return render(request, 'registrar_pago.html', {'reservas': reservas, **contexto_pago})
            except InvalidOperation:
                messages.error(request, 'Ingresa un monto válido para el pago.')
                return render(request, 'registrar_pago.html', {'reservas': reservas, **contexto_pago})
            except ValidationError as error:
                for mensaje in error.messages:
                    messages.error(request, mensaje)
                return render(request, 'registrar_pago.html', {'reservas': reservas, **contexto_pago})

            messages.success(request, f'¡Pago de ${valor} registrado exitosamente para la Reserva #{reserva.pk}!')
            return redirect(f"{reverse('panel_admin')}#tab-pagos")
        else:
            messages.error(request, 'Por favor completa todos los campos del formulario de pago.')

    contexto = {
        'reservas': reservas
    }
    contexto.update(contexto_pago)
    return render(request, 'registrar_pago.html', contexto)

def _sincronizar_producto_con_servicio(producto):
    """Mantiene un producto de Restaurante/Bar disponible como servicio asignable."""
    descripcion = producto.descripcion or f'Producto de {producto.categoria.lower()}'
    Servicio.objects.update_or_create(
        producto_local=producto,
        defaults={
            'nombre': producto.nombre,
            'descripcion': descripcion,
            'precio': producto.precio,
        },
    )


@login_required
def gestionar_producto_local(request):
    destino = f"{reverse('panel_admin')}#tab-{request.POST.get('categoria', 'restaurante').lower()}"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden gestionar restaurante y bar.')
        return redirect('panel_admin')
    if request.method != 'POST':
        messages.error(request, 'Método no permitido.')
        return redirect('panel_admin')

    accion = request.POST.get('accion')
    categoria = request.POST.get('categoria', '').strip()
    if categoria not in dict(ProductoLocal.CATEGORIAS):
        messages.error(request, 'Selecciona una categoría válida.')
        return redirect('panel_admin')

    if accion == 'eliminar':
        producto = get_object_or_404(ProductoLocal, pk=request.POST.get('producto_id'), categoria=categoria)
        servicio_vinculado = Servicio.objects.filter(producto_local=producto).first()
        producto.delete()
        # Conservamos el servicio si ya fue usado en una reserva para no romper el historial.
        if servicio_vinculado and not ServicioReserva.objects.filter(servicio=servicio_vinculado).exists():
            servicio_vinculado.delete()
        messages.success(request, f'Producto eliminado del {categoria.lower()} correctamente.')
        return redirect(destino)

    if accion not in ['crear', 'editar']:
        messages.error(request, 'La acción solicitada no es válida.')
        return redirect(destino)

    producto = (
        get_object_or_404(ProductoLocal, pk=request.POST.get('producto_id'), categoria=categoria)
        if accion == 'editar' else ProductoLocal(categoria=categoria)
    )
    producto.nombre = request.POST.get('nombre', '').strip()
    producto.descripcion = request.POST.get('descripcion', '').strip()
    producto.estado = request.POST.get('estado', 'Disponible')
    if request.FILES.get('imagen'):
        producto.imagen = request.FILES['imagen']
    try:
        producto.precio = Decimal(request.POST.get('precio', '').strip())
        producto.full_clean()
        producto.save()
        _sincronizar_producto_con_servicio(producto)
    except (InvalidOperation, ValueError):
        messages.error(request, 'Ingresa un precio válido.')
    except ValidationError as error:
        for mensaje in error.messages:
            messages.error(request, mensaje)
    else:
        accion_texto = 'creado' if accion == 'crear' else 'actualizado'
        messages.success(request, f'Producto del {categoria.lower()} {accion_texto} correctamente.')
    return redirect(destino)


@login_required
def gestionar_servicio(request):
    destino = f"{reverse('panel_admin')}#tab-servicios"
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden crear servicios.')
        return redirect(destino)

    if request.method != 'POST':
        messages.error(request, 'Método no permitido para crear servicios.')
        return redirect(destino)

    servicio = Servicio(
        nombre=request.POST.get('nombre', '').strip(),
        descripcion=request.POST.get('descripcion', '').strip(),
    )
    try:
        servicio.precio = Decimal(request.POST.get('precio', '').strip())
        if not servicio.precio.is_finite() or servicio.precio < 0:
            raise ValidationError('El precio debe ser un valor válido igual o mayor que cero.')
        servicio.full_clean()
        servicio.save()
    except (InvalidOperation, ValueError):
        messages.error(request, 'Ingresa un precio válido para el servicio.')
    except ValidationError as error:
        for mensaje in error.messages:
            messages.error(request, mensaje)
    else:
        messages.success(request, f'Servicio "{servicio.nombre}" creado correctamente.')

    return redirect(destino)


@login_required
def registrar_servicio_reserva(request):
    """Asocia un servicio adicional a una reserva seleccionada y calcula el subtotal"""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'Acceso denegado para asociar servicios.')
        return redirect('panel_admin')

    reservas = Reserva.objects.all().order_by('-pk')
    servicios = Servicio.objects.all()

    if request.method == 'POST':
        reserva_id = request.POST.get('reserva')
        servicio_id = request.POST.get('servicio')
        cantidad = request.POST.get('cantidad')

        if reserva_id and servicio_id and cantidad:
            try:
                reserva = get_object_or_404(Reserva, pk=reserva_id)
                servicio = get_object_or_404(Servicio, pk=servicio_id)
                cant_int = int(cantidad)

                # Se crea la relación y se guarda (el método save() calcula subtotal automáticamente)
                item_servicio = ServicioReserva(
                    reserva=reserva,
                    servicio=servicio,
                    cantidad=cant_int
                )
                item_servicio.save()

                messages.success(
                    request, 
                    f'¡{cant_int}x {servicio.nombre} asignado(s) exitosamente a la Reserva #{reserva.pk}!'
                )
                return redirect(f"{reverse('panel_admin')}#tab-servicios")

            except Exception:
                messages.error(request, 'Ocurrió un error al cargar el servicio. Intenta nuevamente.')
        else:
            messages.error(request, 'Por favor completa todos los campos del formulario.')

    contexto = {
        'reservas': reservas,
        'servicios': servicios,
    }
    return render(request, 'registrar_servicio_reserva.html', contexto)


@login_required
def imprimir_factura_reserva(request, reserva_id):
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente', 'Recepcionista']):
        messages.error(request, 'No tienes permiso para consultar este comprobante.')
        return redirect('panel_admin')

    reserva = get_object_or_404(
        Reserva.objects.select_related('huesped', 'habitacion__tipo', 'habitacion__alojamiento'),
        pk=reserva_id,
    )
    noches = (reserva.fecha_salida - reserva.fecha_entrada).days
    total_habitacion = reserva.tarifa_noche * noches

    servicios = []
    for item in ServicioReserva.objects.filter(reserva=reserva).select_related('servicio').order_by('pk'):
        subtotal = item.precio_unitario * item.cantidad
        servicios.append({
            'nombre': item.servicio.nombre,
            'descripcion': item.servicio.descripcion,
            'cantidad': item.cantidad,
            'precio_unitario': item.precio_unitario,
            'subtotal': subtotal,
        })

    total_servicios = sum((item['subtotal'] for item in servicios), Decimal('0.00'))
    total_factura = total_habitacion + total_servicios
    pagos_registrados = list(Pago.objects.filter(reserva=reserva).order_by('fecha', 'pk'))
    total_pagado = sum((pago.valor for pago in pagos_registrados), Decimal('0.00'))
    saldo = total_factura - total_pagado

    def formato_cop(valor):
        return f"$ {valor:,.2f}".replace(',', '#').replace('.', ',').replace('#', '.') + ' COP'

    for servicio in servicios:
        servicio['precio_unitario_formateado'] = formato_cop(servicio['precio_unitario'])
        servicio['subtotal_formateado'] = formato_cop(servicio['subtotal'])
    pagos = [
        {
            'fecha': pago.fecha,
            'metodo': pago.metodo,
            'valor_formateado': formato_cop(pago.valor),
        }
        for pago in pagos_registrados
    ]

    contexto = {
        'reserva': reserva,
        'comprobante_numero': f'FAC-{reserva.pk:06d}',
        'fecha_emision': timezone.localdate(),
        'noches': noches,
        'total_habitacion': total_habitacion,
        'total_habitacion_formateado': formato_cop(total_habitacion),
        'precio_noche_formateado': formato_cop(reserva.tarifa_noche),
        'servicios': servicios,
        'total_servicios_formateado': formato_cop(total_servicios),
        'total_factura_formateado': formato_cop(total_factura),
        'pagos': pagos,
        'total_pagado_formateado': formato_cop(total_pagado),
        'saldo_formateado': formato_cop(abs(saldo)),
        'saldo_es_credito': saldo < 0,
        'hotel_nombre': getattr(settings, 'HOTEL_NOMBRE', 'Hotel El Descanso'),
        'hotel_nit': getattr(settings, 'HOTEL_NIT', '') or 'Pendiente de configuración',
        'hotel_telefono': getattr(settings, 'HOTEL_TELEFONO', '') or 'Pendiente de configuración',
        'hotel_direccion': getattr(settings, 'HOTEL_DIRECCION', 'Riohacha, La Guajira'),
    }
    return render(request, 'factura_reserva.html', contexto)


@login_required
def dashboard_reportes(request):
    """Calcula métricas y reportes para Gerencia y Administración."""
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Acceso denegado al panel de reportes.')
        return redirect('panel_admin')

    fecha_hoy = timezone.localdate()
    fecha_inicio_default = fecha_hoy.replace(day=1)
    fecha_inicio_solicitada = request.GET.get('fecha_inicio', '')
    fecha_fin_solicitada = request.GET.get('fecha_fin', '')

    def parsear_fecha(valor):
        try:
            return parse_date(valor) if valor else None
        except ValueError:
            return None

    fecha_inicio_parseada = parsear_fecha(fecha_inicio_solicitada)
    fecha_fin_parseada = parsear_fecha(fecha_fin_solicitada)
    fecha_inicio = fecha_inicio_parseada or fecha_inicio_default
    fecha_fin = fecha_fin_parseada or fecha_hoy
    filtros_reiniciados = bool(
        (fecha_inicio_solicitada and not fecha_inicio_parseada)
        or (fecha_fin_solicitada and not fecha_fin_parseada)
    )
    if fecha_inicio > fecha_fin:
        fecha_inicio = fecha_inicio_default
        fecha_fin = fecha_hoy
        filtros_reiniciados = True

    total_habitaciones = Habitacion.objects.count()
    habitaciones_ocupadas = Habitacion.objects.filter(estado='Ocupada').count()
    habitaciones_disponibles = Habitacion.objects.filter(estado='Disponible').count()
    habitaciones_mantenimiento = Habitacion.objects.filter(estado='Mantenimiento').count()

    porcentaje_ocupacion = 0
    if total_habitaciones > 0:
        porcentaje_ocupacion = round((habitaciones_ocupadas / total_habitaciones) * 100, 1)

    pagos_periodo = Pago.objects.filter(fecha__range=(fecha_inicio, fecha_fin)).select_related('reserva__huesped')
    resumen_pagos = pagos_periodo.aggregate(total=Sum('valor'), cantidad=Count('pk'))
    total_ingresos_pagos = resumen_pagos['total'] or 0
    total_pagos_periodo = resumen_pagos['cantidad'] or 0
    metodos_pago = pagos_periodo.values('metodo').annotate(
        cantidad=Count('pk'),
        total=Sum('valor'),
    ).order_by('-total', 'metodo')
    reservas_periodo = Reserva.objects.filter(
        fecha_entrada__lte=fecha_fin,
        fecha_salida__gt=fecha_inicio,
    )
    total_servicios_vendidos = ServicioReserva.objects.filter(
        fecha_registro__range=(fecha_inicio, fecha_fin),
    ).aggregate(total=Sum('cantidad'))['total'] or 0

    ultimos_pagos = pagos_periodo.order_by('-fecha', '-pk')[:10]
    total_reservas = reservas_periodo.count()

    if request.GET.get('export') == 'csv':
        def campo_csv_seguro(valor):
            texto = str(valor)
            if texto.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')):
                return f"'{texto}"
            return texto

        respuesta = HttpResponse(content_type='text/csv; charset=utf-8')
        respuesta['Content-Disposition'] = (
            f'attachment; filename="reporte_hotel_{fecha_inicio:%Y-%m-%d}_{fecha_fin:%Y-%m-%d}.csv"'
        )
        respuesta.write('\ufeff')
        escritor = csv.writer(respuesta)
        escritor.writerow(['Reporte general del hotel', f'{fecha_inicio:%d/%m/%Y} - {fecha_fin:%d/%m/%Y}'])
        escritor.writerow(['Total recaudado (COP)', total_ingresos_pagos])
        escritor.writerow(['Cantidad de pagos', total_pagos_periodo])
        escritor.writerow(['Servicios vendidos (unidades)', total_servicios_vendidos])
        escritor.writerow(['Reservas con estancia en el periodo', total_reservas])
        escritor.writerow([])
        escritor.writerow(['Fecha', 'Reserva', 'Huésped', 'Método de pago', 'Valor (COP)'])
        for pago in pagos_periodo.order_by('-fecha', '-pk').iterator():
            escritor.writerow([
                pago.fecha.strftime('%d/%m/%Y'),
                pago.reserva_id,
                campo_csv_seguro(pago.reserva.huesped.nombre_completo),
                campo_csv_seguro(pago.metodo),
                pago.valor,
            ])
        escritor.writerow([])
        escritor.writerow(['Servicios registrados'])
        escritor.writerow(['Fecha de registro', 'Reserva', 'Huésped', 'Servicio', 'Cantidad', 'Precio unitario (COP)', 'Subtotal (COP)'])
        servicios_periodo = ServicioReserva.objects.filter(
            fecha_registro__range=(fecha_inicio, fecha_fin),
        ).select_related('reserva__huesped', 'servicio').order_by('fecha_registro', 'pk')
        for item in servicios_periodo.iterator():
            escritor.writerow([
                item.fecha_registro.strftime('%d/%m/%Y'),
                item.reserva_id,
                campo_csv_seguro(item.reserva.huesped.nombre_completo),
                campo_csv_seguro(item.servicio.nombre),
                item.cantidad,
                item.precio_unitario,
                item.precio_unitario * item.cantidad,
            ])
        escritor.writerow([])
        escritor.writerow(['Reservas con estancia en el periodo'])
        escritor.writerow(['Reserva', 'Huésped', 'Habitación', 'Entrada', 'Salida', 'Estado', 'Tarifa por noche (COP)'])
        for reserva in reservas_periodo.select_related('huesped', 'habitacion').order_by('fecha_entrada', 'pk').iterator():
            escritor.writerow([
                reserva.pk,
                campo_csv_seguro(reserva.huesped.nombre_completo),
                campo_csv_seguro(reserva.habitacion.numero),
                reserva.fecha_entrada.strftime('%d/%m/%Y'),
                reserva.fecha_salida.strftime('%d/%m/%Y'),
                campo_csv_seguro(reserva.estado),
                reserva.tarifa_noche,
            ])
        return respuesta

    contexto = {
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'fecha_generacion': fecha_hoy,
        'filtros_reiniciados': filtros_reiniciados,
        'total_habitaciones': total_habitaciones,
        'habitaciones_ocupadas': habitaciones_ocupadas,
        'habitaciones_disponibles': habitaciones_disponibles,
        'habitaciones_mantenimiento': habitaciones_mantenimiento,
        'porcentaje_ocupacion': porcentaje_ocupacion,
        'total_ingresos_pagos': total_ingresos_pagos,
        'total_pagos_periodo': total_pagos_periodo,
        'metodos_pago': metodos_pago,
        'total_servicios_vendidos': total_servicios_vendidos,
        'total_reservas': total_reservas,
        'ultimos_pagos': ultimos_pagos,
    }
    return render(request, 'dashboard_reportes.html', contexto)


def cliente_registro(request):
    """Permite a un nuevo cliente crear su perfil completo en el sistema (CU-01 / RF-001)"""
    if request.method == 'POST':
        nombre = request.POST.get('nombre', '').strip()
        apellido = request.POST.get('apellido', '').strip()
        tipo_documento = request.POST.get('tipo_documento', '').strip()
        documento = request.POST.get('documento', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        correo = request.POST.get('correo', '').strip()
        nacionalidad = request.POST.get('nacionalidad', '').strip()
        password = request.POST.get('password', '').strip()
        confirm_password = request.POST.get('confirm_password', '').strip()

        if all([nombre, apellido, tipo_documento, documento, telefono, correo, nacionalidad, password]):
            # 2. Validar que las contraseñas coincidan
            if password != confirm_password:
                messages.error(request, 'Las contraseñas ingresadas no coinciden.')
            elif not _nombre_valido(nombre) or not _nombre_valido(apellido):
                messages.error(request, 'Los nombres y apellidos solo deben contener letras y espacios.')
            elif not _numero_valido(documento) or not _numero_valido(telefono):
                messages.error(request, 'El documento y el teléfono solo deben contener números.')
            elif tipo_documento not in dict(Huesped.TIPOS_DOCUMENTO):
                messages.error(request, 'Selecciona un tipo de documento válido.')
            elif nacionalidad not in dict(Huesped.NACIONALIDADES):
                messages.error(request, 'Selecciona una nacionalidad válida.')
            # 3. Validar duplicados
            elif Huesped.objects.filter(documento=documento).exists():
                messages.error(request, 'Ya existe un usuario registrado con este número de documento.')
            elif Huesped.objects.filter(correo=correo).exists():
                messages.error(request, 'Ya existe un usuario registrado con este correo electrónico.')
            else:
                # Guardar el nuevo perfil de cliente
                huesped = Huesped.objects.create(
                    nombre=nombre,
                    apellido=apellido,
                    tipo_documento=tipo_documento,
                    documento=documento,
                    telefono=telefono,
                    correo=correo,
                    nacionalidad=nacionalidad,
                    password=make_password(password)
                )
                try:
                    _enviar_correo_bienvenida(request, huesped)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception('No se pudo enviar el correo de bienvenida')
                messages.success(request, f'¡Registro completado exitosamente! Bienvenido, {huesped.nombre_completo}.')
                
                # Iniciar sesión automáticamente
                request.session['cliente_id'] = huesped.pk
                return redirect('cliente_perfil')
        else:
            messages.error(request, 'Por favor completa todos los campos obligatorios.')

    return render(request, 'cliente_registro_didactico.html', {
        'tipos_documento': Huesped.TIPOS_DOCUMENTO,
        'nacionalidades': Huesped.NACIONALIDADES,
        'datos': request.POST if request.method == 'POST' else {},
    })


def _enviar_correo_bienvenida(request, huesped):
    """Envía la bienvenida sin incluir ni revelar la contraseña del huésped."""
    if settings.EMAIL_BACKEND.endswith('console.EmailBackend'):
        raise RuntimeError('El correo está en modo consola; falta configurar SMTP.')
    contexto = {
        'huesped': huesped,
        'portal_url': request.build_absolute_uri(reverse('cliente_portal')),
    }
    correo = EmailMultiAlternatives(
        subject='Bienvenido a Hotel El Descanso',
        body=render_to_string('emails/bienvenida_huesped.txt', contexto),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[huesped.correo],
    )
    correo.attach_alternative(render_to_string('emails/bienvenida_huesped.html', contexto), 'text/html')
    correo.send(fail_silently=False)


def _enviar_correo_recuperacion(request, huesped, token):
    if settings.EMAIL_BACKEND.endswith('console.EmailBackend'):
        raise RuntimeError('El correo está en modo consola; falta configurar SMTP.')
    contexto = {
        'huesped': huesped,
        'reset_url': request.build_absolute_uri(
            reverse('cliente_restablecer_password', kwargs={'token': token})
        ),
    }
    correo = EmailMultiAlternatives(
        subject='Recupera tu contraseña | Hotel El Descanso',
        body=render_to_string('emails/recuperacion_password.txt', contexto),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[huesped.correo],
    )
    correo.attach_alternative(render_to_string('emails/recuperacion_password.html', contexto), 'text/html')
    correo.send(fail_silently=False)


def cliente_recuperar_password(request):
    """Solicita un enlace temporal sin revelar si existe el correo."""
    if request.method == 'POST':
        correo = request.POST.get('correo', '').strip().lower()
        huesped = Huesped.objects.filter(correo__iexact=correo).first()
        if huesped:
            token = signing.dumps(
                {'huesped_id': huesped.pk, 'password_hash': huesped.password},
                salt='cliente-password-reset',
            )
            try:
                _enviar_correo_recuperacion(request, huesped, token)
            except Exception:
                import logging
                logging.getLogger(__name__).exception('No se pudo enviar recuperación de contraseña')
        messages.success(request, 'Si el correo está registrado, recibirás un enlace para recuperar tu contraseña.')
        return redirect('cliente_recuperar_password')
    return render(request, 'cliente_recuperar_password.html')


def cliente_restablecer_password(request, token):
    """Cambia la contraseña con un token firmado, válido por una hora y de un solo uso."""
    try:
        datos = signing.loads(token, salt='cliente-password-reset', max_age=3600)
        huesped = Huesped.objects.get(pk=datos['huesped_id'])
        if datos['password_hash'] != huesped.password:
            raise signing.BadSignature('El token ya fue utilizado')
    except (signing.BadSignature, signing.SignatureExpired, Huesped.DoesNotExist, KeyError, TypeError):
        messages.error(request, 'El enlace de recuperación no es válido o ya expiró.')
        return redirect('cliente_recuperar_password')

    if request.method == 'POST':
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')
        if len(password) < 8:
            messages.error(request, 'La contraseña debe tener al menos 8 caracteres.')
        elif password != confirm_password:
            messages.error(request, 'Las contraseñas no coinciden.')
        else:
            huesped.password = make_password(password)
            huesped.save(update_fields=['password'])
            request.session['cliente_id'] = huesped.pk
            messages.success(request, 'Tu contraseña fue actualizada correctamente.')
            return redirect('cliente_perfil')

    return render(request, 'cliente_restablecer_password.html', {'huesped': huesped})


def cliente_portal(request):
    """Portal privado donde el cliente consulta disponibilidad y realiza su reserva (CU-05 / CU-07)"""
    cliente_id = request.session.get('cliente_id')
    
    # Si no ha iniciado sesión / registrado, lo redirigimos al registro
    if not cliente_id:
        return redirect('cliente_registro')

    cliente = get_object_or_404(Huesped, pk=cliente_id)
    datos_fechas = request.POST if request.method == 'POST' else request.GET
    fecha_entrada = parse_date(datos_fechas.get('fecha_entrada', ''))
    fecha_salida = parse_date(datos_fechas.get('fecha_salida', ''))
    habitaciones_disponibles = (
        _habitaciones_disponibles_para_fechas(fecha_entrada, fecha_salida)
        if fecha_entrada and fecha_salida and fecha_entrada >= timezone.localdate()
        else Habitacion.objects.none()
    )
    mis_reservas = Reserva.objects.filter(huesped=cliente).order_by('-pk')

    if request.method == 'POST':
        habitacion_id = request.POST.get('habitacion')
        fecha_entrada_str = request.POST.get('fecha_entrada')
        fecha_salida_str = request.POST.get('fecha_salida')

        if habitacion_id and fecha_entrada_str and fecha_salida_str:
            try:
                fecha_entrada = parse_date(fecha_entrada_str)
                fecha_salida = parse_date(fecha_salida_str)
                if not fecha_entrada or not fecha_salida:
                    raise ValidationError('Selecciona fechas de entrada y salida validas.')
                habitacion = Habitacion.objects.get(pk=habitacion_id)

                reserva = Reserva(
                    huesped=cliente,
                    habitacion=habitacion,
                    fecha_entrada=fecha_entrada,
                    fecha_salida=fecha_salida
                )
                reserva.save()  # Ejecuta las validaciones de clean()

                messages.success(request, f'¡Reserva #{reserva.pk} creada exitosamente para la Habitación {habitacion.numero}!')
                return redirect(
                    f"{reverse('cliente_portal')}?fecha_entrada={fecha_entrada:%Y-%m-%d}"
                    f"&fecha_salida={fecha_salida:%Y-%m-%d}"
                )

            except ValidationError as e:
                for error in e.messages:
                    messages.error(request, error)
            except Exception:
                messages.error(request, 'Ocurrió un error al procesar la reserva. Intenta nuevamente.')

    contexto = {
        'cliente': cliente,
        'habitaciones': habitaciones_disponibles,
        'mis_reservas': mis_reservas,
        'fecha_entrada': fecha_entrada,
        'fecha_salida': fecha_salida,
        'hoy': timezone.localdate(),
        'disponibilidad_consultada': bool(fecha_entrada and fecha_salida),
    }
    return render(request, 'cliente_portal.html', contexto)


def cliente_logout(request):
    """Cierra la sesión del cliente"""
    if 'cliente_id' in request.session:
        del request.session['cliente_id']
    messages.info(request, 'Has cerrado sesión correctamente.')
    return redirect('inicio')

def inicio_publico(request):
    """Página principal del hotel visible para cualquier visitante"""
    alojamiento = Alojamiento.objects.first()  # Hotel El Descanso
    habitaciones = Habitacion.objects.filter(estado='Disponible')
    contenido_inicio = ContenidoInicio.objects.filter(pk=1).first()
    
    contexto = {
        'alojamiento': alojamiento,
        'habitaciones': habitaciones,
        'contenido_inicio': contenido_inicio,
    }
    return render(request, 'landing_hotel_didactico.html', contexto)


def catalogo_local_publico(request, categoria):
    """Muestra el catálogo público completo de Restaurante o Bar."""
    configuracion = {
        'Restaurante': {
            'titulo': 'Restaurante',
            'descripcion': 'Descubre nuestros platos preparados para disfrutar durante tu estadía.',
            'icono': 'bi-egg-fried',
            'vacio': 'Aún estamos preparando nuestro menú de restaurante.',
        },
        'Bar': {
            'titulo': 'Bar',
            'descripcion': 'Conoce nuestras bebidas y opciones disponibles en el hotel.',
            'icono': 'bi-cup-straw',
            'vacio': 'Aún estamos preparando nuestro catálogo de bebidas.',
        },
    }.get(categoria)
    if configuracion is None:
        return redirect('inicio')

    productos = ProductoLocal.objects.filter(categoria=categoria).order_by('nombre')
    contenido_inicio = ContenidoInicio.objects.filter(pk=1).first()
    return render(request, 'catalogo_local_publico.html', {
        'alojamiento': Alojamiento.objects.first(),
        'contenido_inicio': contenido_inicio,
        'productos': productos,
        'categoria': categoria,
        **configuracion,
    })


@login_required
def gestionar_contenido_inicio(request):
    destino = reverse('gestionar_contenido_inicio')
    if not _usuario_tiene_rol(request.user, ['Administrador', 'Gerente']):
        messages.error(request, 'Solo Administradores y Gerentes pueden editar la página de inicio.')
        return redirect('panel_admin')

    contenido, _ = ContenidoInicio.objects.get_or_create(pk=1)
    if request.method == 'POST':
        campos_imagen = (
            'imagen_principal',
            'imagen_promocion_izquierda',
            'imagen_promocion_derecha',
            'imagen_instalacion_1',
            'imagen_instalacion_2',
            'imagen_instalacion_3',
        )
        imagenes_subidas = {
            campo: request.FILES.get(campo)
            for campo in campos_imagen
            if request.FILES.get(campo)
        }
        if any(imagen.size > 5 * 1024 * 1024 for imagen in imagenes_subidas.values()):
            messages.error(request, 'Cada imagen debe pesar máximo 5 MB.')
            return redirect(destino)

        imagenes_anteriores = {}
        for campo in campos_imagen:
            imagen_actual = getattr(contenido, campo)
            imagenes_anteriores[campo] = imagen_actual
            if request.POST.get(f'eliminar_{campo}') == 'on':
                setattr(contenido, campo, None)
            if campo in imagenes_subidas:
                setattr(contenido, campo, imagenes_subidas[campo])

        contenido.titulo_promocion_izquierda = request.POST.get('titulo_promocion_izquierda', '').strip()
        contenido.descripcion_promocion_izquierda = request.POST.get('descripcion_promocion_izquierda', '').strip()
        contenido.titulo_promocion_derecha = request.POST.get('titulo_promocion_derecha', '').strip()
        contenido.descripcion_promocion_derecha = request.POST.get('descripcion_promocion_derecha', '').strip()

        try:
            contenido.full_clean()
            contenido.save()
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
            return redirect(destino)
        else:
            for campo, imagen_anterior in imagenes_anteriores.items():
                imagen_nueva = getattr(contenido, campo)
                if imagen_anterior and imagen_anterior != imagen_nueva:
                    imagen_anterior.delete(save=False)
            messages.success(request, 'La presentación y las promociones se actualizaron correctamente.')
            return redirect(destino)

    return render(request, 'gestionar_contenido_inicio.html', {'contenido': contenido})


def cliente_perfil(request):
    """Perfil del cliente registrado donde consulta sus reservas y pagos (RN08)"""
    cliente_id = request.session.get('cliente_id')
    
    # Si no ha iniciado sesión, se le solicita registrarse o ingresar
    if not cliente_id:
        messages.info(request, "Por favor regístrate o inicia sesión para acceder a tu perfil.")
        return redirect('cliente_registro')

    cliente = get_object_or_404(Huesped, pk=cliente_id)
    
    # Consultar reservas del cliente con sus pagos asociados
    reservas_cliente = Reserva.objects.filter(huesped=cliente).order_by('-pk')
    
    # Construir un resumen detallado de cada reserva (Pagos y Saldos)
    lista_reservas_detalle = []
    for r in reservas_cliente:
        total_pagado = Pago.objects.filter(reserva=r).aggregate(total=Sum('valor'))['total'] or 0
        
        # Cálculo de días de estadía y costo estimado de habitación
        dias = (r.fecha_salida - r.fecha_entrada).days
        if dias <= 0:
            dias = 1
        
        # --- LÍNEAS CORREGIDAS ---
        precio_habitacion = r.habitacion.precio if hasattr(r.habitacion, 'precio') and r.habitacion.precio else 100000
        costo_total = dias * precio_habitacion
        saldo_pendiente = max(0, costo_total - float(total_pagado))

        lista_reservas_detalle.append({
            'reserva': r,
            'dias': dias,
            'costo_total': costo_total,
            'total_pagado': total_pagado,
            'saldo_pendiente': saldo_pendiente,
            'pagos': Pago.objects.filter(reserva=r)
        })

    contexto = {
        'cliente': cliente,
        'reservas_detalle': lista_reservas_detalle,
    }
    return render(request, 'cliente_perfil.html', contexto)
def login_admin(request):
    """Vista de Login exclusivo para Personal / Administración"""
    if request.method == 'POST':
        usuario_input = request.POST.get('username')
        password_input = request.POST.get('password')

        user = authenticate(request, username=usuario_input, password=password_input)
        if user is not None:
            login(request, user)
            messages.success(request, f'¡Bienvenido {user.username}! Has ingresado al Panel Administrativo.')
            return redirect('panel_admin')
        else:
            messages.error(request, 'Usuario o contraseña incorrectos.')

    return render(request, 'login_admin_didactico.html')


def logout_admin(request):
    """Cierra la sesión del administrador"""
    logout(request)
    messages.info(request, 'Has cerrado la sesión correctamente.')
    return redirect('inicio')
