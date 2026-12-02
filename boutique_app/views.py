from django.shortcuts import render, get_object_or_404
from django.core.exceptions import ValidationError
from django.contrib.auth import authenticate

# REST Framework
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated

# JWT
import uuid
from datetime import datetime, timezone as zona_utc

from django.contrib.auth import login as iniciar_sesion
from django.contrib.auth import logout as cerrar_sesion
from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.csrf import ensure_csrf_cookie

from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .decoradores import sesion_requerida

from .autenticacion import AutenticacionSesionJWT
from .models import Prenda, SesionAcceso

# SWAGGER
from drf_spectacular.utils import extend_schema

@ensure_csrf_cookie
def login(request):
    return render(request, 'boutique_app/login.html')

def catalogo(request):
    return render(request, 'boutique_app/catalogo.html')

@sesion_requerida
def gestion(request):
    return render(request, 'boutique_app/gestion.html')

def detalle(request, id):
    return render(request, 'boutique_app/detalle.html')

@sesion_requerida
def crear(request):
    return render(request, 'boutique_app/crear.html')

@sesion_requerida
def editar(request, id):
    return render(request, 'boutique_app/editar.html')

@sesion_requerida
def eliminar(request, id):
    return render(request, 'boutique_app/eliminar.html')


def crear_refresh(usuario, sesion):
    refresh = RefreshToken.for_user(usuario)
    refresh["sid"] = str(sesion.id)
    return refresh


def expiracion_refresh(refresh):
    return datetime.fromtimestamp(refresh["exp"], tz=zona_utc.utc)

def poner_cookie_refresh(respuesta, refresh):
    respuesta.set_cookie(
        key="refresh_token",
        value=str(refresh),
        max_age=7 * 24 * 60 * 60,
        httponly=True,
        secure=False,
        samesite="Lax",
    )

ESQUEMA_LOGIN = {
    "type": "object",
    "required": ["username", "password"],
    "properties": {
        "username": {"type": "string"},
        "password": {"type": "string", "format": "password"},
    },
}

ESQUEMA_PRENDA_ENTRADA = {
    "type": "object",
    "required": [
        "nombre", "categoria", "color", "talla", "precio", "stock"
    ],
    "properties": {
        "nombre": {"type": "string", "maxLength": 20},
        "descripcion": {"type": "string", "nullable": True},
        "categoria": {
            "type": "string",
            "enum": ["polera", "chaleco", "camisa", "chaqueta"],
        },
        "color": {"type": "string", "example": "#0000FF"},
        "talla": {
            "type": "string",
            "enum": ["xs", "s", "m", "l", "xl", "xxl"],
        },
        "precio": {"type": "string", "example": "12990.00"},
        "stock": {"type": "integer", "minimum": 0},
    },
}

ESQUEMA_PRENDA_SALIDA = {
    "type": "object",
    "properties": {
        "id": {"type": "integer"},
        **ESQUEMA_PRENDA_ENTRADA["properties"],
        "creado": {"type": "string", "format": "date-time"},
        "actualizado": {"type": "string", "format": "date-time"},
    },
}

ESQUEMA_PRENDA_GUARDADA = {
    "type": "object",
    "required": ["mensaje", "prenda"],
    "properties": {
        "mensaje": {"type": "string"},
        "prenda": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                **ESQUEMA_PRENDA_ENTRADA["properties"],
                "precio": {"type": "number", "example": 12990.00},
            },
        },
    },
}

ESQUEMA_ERROR = {
    "type": "object",
    "description": "Mensaje de error o errores por campo.",
}

@method_decorator(csrf_protect, name="dispatch")
class LoginAPI(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary="Iniciar sesión",
        request={"application/json": ESQUEMA_LOGIN},
        responses={
            200: {
                "type": "object",
                "properties": {
                    "mensaje": {"type": "string"},
                    "usuario": {"type": "string"},
                    "access": {"type": "string"},
                },
            },
            400: ESQUEMA_ERROR,
            401: ESQUEMA_ERROR,
        },
        auth=[],
    )
    def post(self, request):
        username = request.data.get("username")
        password = request.data.get("password")

        if not username or not password:
            return Response(
                {"error": "Debes ingresar usuario y contraseña."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        usuario = authenticate(username=username, password=password)

        if usuario is None:
            return Response(
                {"error": "Usuario o contraseña incorrectos."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        with transaction.atomic():
            sesion = SesionAcceso.objects.create(
                usuario=usuario,
                refresh_jti=str(uuid.uuid4()),
                expira=timezone.now() + timezone.timedelta(days=7),
            )

            refresh = crear_refresh(usuario, sesion)
            sesion.refresh_jti = str(refresh["jti"])
            sesion.expira = expiracion_refresh(refresh)
            sesion.save(update_fields=["refresh_jti", "expira"])

        iniciar_sesion(request._request, usuario)
        request._request.session["sid"] = str(sesion.id)

        respuesta = Response(
            {
                "mensaje": "Autenticación correcta.",
                "usuario": usuario.username,
                "access": str(refresh.access_token),
            },
            status=status.HTTP_200_OK,
        )
        poner_cookie_refresh(respuesta, refresh)
        return respuesta


@method_decorator(csrf_protect, name="dispatch")
class RenovarTokenAPI(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary="Renovar Access Token",
        request=None,
        responses={
            200: {
                "type": "object",
                "properties": {"access": {"type": "string"}},
            },
            401: ESQUEMA_ERROR,
            403: ESQUEMA_ERROR,
        },
        auth=[],
    )
    def post(self, request):
        texto_refresh = request.COOKIES.get("refresh_token")

        if not texto_refresh:
            return Response(
                {"error": "Falta el Refresh Token."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            refresh_anterior = RefreshToken(texto_refresh)
            sid = uuid.UUID(str(refresh_anterior["sid"]))
            usuario_id = refresh_anterior["user_id"]
            jti_anterior = str(refresh_anterior["jti"])
        except (TokenError, KeyError, TypeError, ValueError, AttributeError):
            return Response(
                {"error": "Refresh Token inválido o vencido."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        with transaction.atomic():
            sesion = (
                SesionAcceso.objects.select_for_update()
                .select_related("usuario")
                .filter(id=sid, usuario_id=usuario_id)
                .first()
            )

            if (
                sesion is None
                or not sesion.activa
                or sesion.refresh_jti != jti_anterior
            ):
                return Response(
                    {"error": "Sesión vencida, revocada o ya renovada."},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            refresh_anterior.blacklist()

            refresh_nuevo = crear_refresh(sesion.usuario, sesion)
            sesion.refresh_jti = str(refresh_nuevo["jti"])
            sesion.expira = expiracion_refresh(refresh_nuevo)
            sesion.save(update_fields=["refresh_jti", "expira"])

        respuesta = Response(
            {"access": str(refresh_nuevo.access_token)},
            status=status.HTTP_200_OK,
        )
        poner_cookie_refresh(respuesta, refresh_nuevo)
        return respuesta


class VerSesionAPI(APIView):
    authentication_classes = [AutenticacionSesionJWT]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Consultar sesión",
        responses={
            200: {
                "type": "object",
                "properties": {
                    "usuario": {"type": "string"},
                    "sesion": {"type": "string", "format": "uuid"},
                },
            },
            401: ESQUEMA_ERROR,
        },
        auth=[{"bearerAuth": []}],
    )
    def get(self, request):
        return Response(
            {
                "usuario": request.user.username,
                "sesion": request.auth["sid"],
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(csrf_protect, name="dispatch")
class LogoutAPI(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary="Cerrar sesión",
        request=None,
        responses={204: None, 403: ESQUEMA_ERROR},
        auth=[],
    )
    def post(self, request):
        sid = request._request.session.get("sid")
        texto_refresh = request.COOKIES.get("refresh_token")

        if sid and request._request.user.is_authenticated:
            SesionAcceso.objects.filter(
                id=sid,
                usuario=request._request.user,
                revocada__isnull=True,
            ).update(revocada=timezone.now())

        if texto_refresh:
            try:
                RefreshToken(texto_refresh).blacklist()
            except TokenError:
                pass

        cerrar_sesion(request._request)

        respuesta = Response(status=status.HTTP_204_NO_CONTENT)
        respuesta.delete_cookie("refresh_token", samesite="Lax")
        return respuesta


class CatalogoAPI(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        summary="Consultar catálogo público",
        responses={
            200: {
                "oneOf": [
                    {"type": "array", "items": ESQUEMA_PRENDA_SALIDA},
                    ESQUEMA_PRENDA_SALIDA,
                ]
            },
            404: ESQUEMA_ERROR,
        },
        auth=[],
    )
    def get(self, request, id=None):
        if id is not None:
            prenda = get_object_or_404(Prenda, id=id)

            return Response({
                'id': prenda.id,
                'nombre': prenda.nombre,
                'descripcion': prenda.descripcion,
                'categoria': prenda.categoria,
                'color': prenda.color,
                'talla': prenda.talla,
                'precio': prenda.precio,
                'stock': prenda.stock,
                'creado': prenda.creado,
                'actualizado': prenda.actualizado
            }, status=status.HTTP_200_OK)

        prendas = Prenda.objects.all()
        datos = []

        for prenda in prendas:
            datos.append({
                'id': prenda.id,
                'nombre': prenda.nombre,
                'descripcion': prenda.descripcion,
                'categoria': prenda.categoria,
                'color': prenda.color,
                'talla': prenda.talla,
                'precio': prenda.precio,
                'stock': prenda.stock,
                'creado': prenda.creado,
                'actualizado': prenda.actualizado
            })

        return Response(datos, status=status.HTTP_200_OK)

def validar_prenda(prenda):
    if not isinstance(prenda.nombre, str) or not prenda.nombre.strip():
        raise ValidationError({"nombre": "Escribe un nombre válido."})

    prenda.nombre = prenda.nombre.strip()
    prenda.full_clean()

    if prenda.precio <= 0:
        raise ValidationError({"precio": "El precio debe ser mayor que cero."})

class PrendasAPI(APIView):
    authentication_classes = [AutenticacionSesionJWT]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Listar prendas o consultar una por ID",
        responses={
            200: {
                "oneOf": [
                    {"type": "array", "items": ESQUEMA_PRENDA_SALIDA},
                    ESQUEMA_PRENDA_SALIDA,
                ]
            },
            401: ESQUEMA_ERROR,
            404: ESQUEMA_ERROR,
        },
        auth=[{"bearerAuth": []}],
    )
    def get(self, request, id=None):
            if id is not None:
                prenda = get_object_or_404(Prenda, id=id)
    
                return Response({
                    'id': prenda.id,
                    'nombre': prenda.nombre,
                    'descripcion': prenda.descripcion,
                    'categoria': prenda.categoria,
                    'color': prenda.color,
                    'talla': prenda.talla,
                    'precio': prenda.precio,
                    'stock': prenda.stock,
                    'creado': prenda.creado,
                    'actualizado': prenda.actualizado
                }, status=status.HTTP_200_OK)
    
            prendas = Prenda.objects.all()
            datos = []
    
            for prenda in prendas:
                datos.append({
                    'id': prenda.id,
                    'nombre': prenda.nombre,
                    'descripcion': prenda.descripcion,
                    'categoria': prenda.categoria,
                    'color': prenda.color,
                    'talla': prenda.talla,
                    'precio': prenda.precio,
                    'stock': prenda.stock,
                    'creado': prenda.creado,
                    'actualizado': prenda.actualizado
                })
    
            return Response(datos, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Crear prenda",
        request={"application/json": ESQUEMA_PRENDA_ENTRADA},
        responses={
            201: ESQUEMA_PRENDA_GUARDADA,
            400: ESQUEMA_ERROR,
            401: ESQUEMA_ERROR,
        },
        auth=[{"bearerAuth": []}],
    )
    def post(self, request):
        datos = request.data

        campos_obligatorios = [
            'nombre',
            'categoria',
            'color',
            'talla',
            'precio',
            'stock'
        ]

        faltantes = [
            campo for campo in campos_obligatorios
            if datos.get(campo) in [None, '']
        ]

        if faltantes:
            return Response({
                'error': 'Faltan campos obligatorios.',
                'campos': faltantes
            }, status=status.HTTP_400_BAD_REQUEST)

        prenda = Prenda(
            nombre=datos.get('nombre'),
            descripcion=datos.get('descripcion'),
            categoria=datos.get('categoria'),
            color=datos.get('color'),
            talla=datos.get('talla'),
            precio=datos.get('precio'),
            stock=datos.get('stock')
        )

        try:
            validar_prenda(prenda)
        except ValidationError as error:
            return Response(
                {"errores": error.message_dict},
                status=status.HTTP_400_BAD_REQUEST,
            )

        prenda.save()

        return Response({
            'mensaje': 'Prenda creada correctamente.',
            'prenda': {
                'id': prenda.id,
                'nombre': prenda.nombre,
                'descripcion': prenda.descripcion,
                'categoria': prenda.categoria,
                'color': prenda.color,
                'talla': prenda.talla,
                'precio': prenda.precio,
                'stock': prenda.stock
            }
        }, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Actualizar prenda por ID",
        request={"application/json": ESQUEMA_PRENDA_ENTRADA},
        responses={
            200: ESQUEMA_PRENDA_GUARDADA,
            400: ESQUEMA_ERROR,
            401: ESQUEMA_ERROR,
            404: ESQUEMA_ERROR,
        },
        auth=[{"bearerAuth": []}],
    )
    def put(self, request, id):
        prenda = get_object_or_404(Prenda, id=id)
        datos = request.data

        campos_obligatorios = [
            'nombre',
            'categoria',
            'color',
            'talla',
            'precio',
            'stock'
        ]

        faltantes = [
            campo for campo in campos_obligatorios
            if datos.get(campo) in [None, '']
        ]

        if faltantes:
            return Response({
                'error': 'Faltan campos obligatorios.',
                'campos': faltantes
            }, status=status.HTTP_400_BAD_REQUEST)

        prenda.nombre = datos.get('nombre')
        prenda.descripcion = datos.get('descripcion')
        prenda.categoria = datos.get('categoria')
        prenda.color = datos.get('color')
        prenda.talla = datos.get('talla')
        prenda.precio = datos.get('precio')
        prenda.stock = datos.get('stock')

        try:
            validar_prenda(prenda)
        except ValidationError as error:
            return Response(
                {"errores": error.message_dict},
                status=status.HTTP_400_BAD_REQUEST,
            )

        prenda.save()

        return Response({
            'mensaje': 'Prenda actualizada correctamente.',
            'prenda': {
                'id': prenda.id,
                'nombre': prenda.nombre,
                'descripcion': prenda.descripcion,
                'categoria': prenda.categoria,
                'color': prenda.color,
                'talla': prenda.talla,
                'precio': prenda.precio,
                'stock': prenda.stock
            }
        }, status=status.HTTP_200_OK)


    @extend_schema(
        summary="Eliminar prenda por ID",
        responses={
            200: {
                "type": "object",
                "properties": {"mensaje": {"type": "string"}},
            },
            401: ESQUEMA_ERROR,
            404: ESQUEMA_ERROR,
        },
        auth=[{"bearerAuth": []}],
    )
    def delete(self, request, id):
        prenda = get_object_or_404(Prenda, id=id)
        prenda.delete()

        return Response({
            'mensaje': 'Prenda eliminada correctamente.'
        }, status=status.HTTP_200_OK)