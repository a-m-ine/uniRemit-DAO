import json
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

from remit.domain import GOVERNORATES, DomainError
from remit.models import Passkey, SMSChallenge, StakeholderUser


class AuthThrottle(SimpleRateThrottle):
    scope = "auth"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class IdentityThrottle(AuthThrottle):
    scope = "identity"

    def get_cache_key(self, request, view):
        if request.user.is_authenticated:
            return self.cache_format % {"scope": self.scope, "ident": f"user-{request.user.pk}"}
        return super().get_cache_key(request, view)


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=10, max_length=128, trim_whitespace=False)
    governorate = serializers.ChoiceField(choices=GOVERNORATES, required=False)
    preferred_dialect = serializers.ChoiceField(choices=("fr", "ar-TN"), required=False)

    class Meta:
        model = StakeholderUser
        fields = ["username", "password", "governorate", "preferred_dialect"]

    def validate(self, attrs):
        try:
            validate_password(attrs["password"], StakeholderUser(username=attrs["username"]))
        except ValidationError as error:
            raise serializers.ValidationError({"password": error.messages}) from error
        return attrs

    def create(self, validated_data):
        try:
            with transaction.atomic():
                return StakeholderUser.objects.create_user(**validated_data, role=StakeholderUser.Role.INVESTOR)
        except IntegrityError as error:
            raise serializers.ValidationError({"username": "Ce compte existe déjà."}) from error


class StakeholderTokenSerializer(TokenObtainPairSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].trim_whitespace = False

    def validate(self, attrs):
        try:
            return super().validate(attrs)
        except AuthenticationFailed:
            # Older API registrations removed whitespace around the password.
            password = attrs["password"].strip()
            if password == attrs["password"]:
                raise
            return super().validate({**attrs, "password": password})

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["governorate"] = user.governorate
        token["wallet_address"] = user.wallet_address
        return token


class LoginTokenView(TokenObtainPairView):
    serializer_class = StakeholderTokenSerializer
    throttle_classes = [AuthThrottle]


class RefreshTokenView(TokenRefreshView):
    throttle_classes = [AuthThrottle]


def tokens(user):
    refresh = StakeholderTokenSerializer.get_token(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh), "role": user.role}


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def register(request):
    data = RegisterSerializer(data=request.data)
    data.is_valid(raise_exception=True)
    return Response(tokens(data.save()), status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([IdentityThrottle])
def sms_start(request):
    if not settings.DEMO_MODE:
        raise DomainError("Le simulateur SMS n’est pas configuré pour cet environnement.", 503)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        StakeholderUser.objects.select_for_update().get(pk=request.user.pk)
        SMSChallenge.objects.update_or_create(user=request.user, defaults={
            "code_hash": make_password(code), "expires_at": timezone.now() + timedelta(minutes=5), "attempts": 0,
        })
    return Response({"expires_in": 300, "demo_sms": code})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([IdentityThrottle])
def sms_verify(request):
    if not settings.DEMO_MODE:
        raise DomainError("Le simulateur SMS n’est pas activé.", 503)
    code = request.data.get("code")
    if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal():
        raise DomainError("Le code doit contenir six chiffres.", 400)
    with transaction.atomic():
        user = StakeholderUser.objects.select_for_update().get(pk=request.user.pk)
        challenge = SMSChallenge.objects.filter(user=user).first()
        if not challenge or challenge.attempts >= 5 or challenge.expires_at <= timezone.now():
            return Response({"detail": "Demandez un nouveau code."}, status=400)
        if not check_password(code, challenge.code_hash):
            challenge.attempts += 1
            challenge.save(update_fields=["attempts"])
            return Response({"detail": "Code incorrect."}, status=400)
        user.identity_verified_at = timezone.now()
        user.save(update_fields=["identity_verified_at"])
        challenge.delete()
    return Response({"identity_verified": True})


def descriptors(user):
    return [PublicKeyCredentialDescriptor(id=base64url_to_bytes(key))
            for key in Passkey.objects.filter(user=user).values_list("credential_id", flat=True)]


def store_challenge(request, purpose, options, user):
    request.session[f"passkey_{purpose}"] = {
        "challenge": bytes_to_base64url(options.challenge), "user_id": user.pk if user else None,
        "issued": timezone.now().timestamp(),
    }
    return Response(json.loads(options_to_json(options)))


def take_challenge(request, purpose):
    data = request.session.pop(f"passkey_{purpose}", None)
    if data is None or timezone.now().timestamp() - data["issued"] > 150:
        raise DomainError("La demande passkey a expiré.", 400)
    return data


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([IdentityThrottle])
def passkey_create_options(request):
    options = generate_registration_options(
        rp_id=settings.WEBAUTHN_RP_ID, rp_name="TuniRemit",
        user_name=request.user.username, user_id=str(request.user.pk).encode(),
        timeout=120_000, exclude_credentials=descriptors(request.user),
        authenticator_selection=AuthenticatorSelectionCriteria(user_verification=UserVerificationRequirement.REQUIRED),
    )
    return store_challenge(request, "create", options, request.user)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([IdentityThrottle])
def passkey_create_verify(request):
    challenge = take_challenge(request, "create")
    if challenge["user_id"] != request.user.pk:
        raise DomainError("Défi passkey non associé à ce compte.", 403)
    try:
        result = verify_registration_response(
            credential=request.data, expected_challenge=base64url_to_bytes(challenge["challenge"]),
            expected_origin=settings.WEBAUTHN_ORIGIN, expected_rp_id=settings.WEBAUTHN_RP_ID,
            require_user_verification=True,
        )
        with transaction.atomic():
            Passkey.objects.create(
                user=request.user, credential_id=bytes_to_base64url(result.credential_id),
                public_key=result.credential_public_key, sign_count=result.sign_count,
            )
            if settings.DEMO_MODE:
                StakeholderUser.objects.filter(pk=request.user.pk).update(identity_verified_at=timezone.now())
    except (WebAuthnException, IntegrityError, ValueError, TypeError) as error:
        raise DomainError("Attestation passkey invalide ou déjà utilisée.", 400) from error
    return Response({"passkey_registered": True}, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def passkey_login_options(request):
    username = request.data.get("username", "")
    user = StakeholderUser.objects.filter(username=username, is_active=True).first() if isinstance(username, str) else None
    keys = descriptors(user) if user else []
    # A placeholder keeps the same public API response shape for unknown users.
    options = generate_authentication_options(
        rp_id=settings.WEBAUTHN_RP_ID, timeout=120_000,
        allow_credentials=keys or [PublicKeyCredentialDescriptor(id=secrets.token_bytes(32))],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return store_challenge(request, "login", options, user)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def passkey_login_verify(request):
    challenge = take_challenge(request, "login")
    credential_id = request.data.get("id", "")
    if not isinstance(credential_id, str):
        raise DomainError("Authentification passkey invalide.", 400)
    try:
        with transaction.atomic():
            passkey = Passkey.objects.select_for_update().select_related("user").get(
                credential_id=credential_id, user_id=challenge["user_id"], user__is_active=True,
            )
            result = verify_authentication_response(
                credential=request.data, expected_challenge=base64url_to_bytes(challenge["challenge"]),
                expected_rp_id=settings.WEBAUTHN_RP_ID, expected_origin=settings.WEBAUTHN_ORIGIN,
                credential_public_key=bytes(passkey.public_key), credential_current_sign_count=passkey.sign_count,
                require_user_verification=True,
            )
            passkey.sign_count = result.new_sign_count
            passkey.save(update_fields=["sign_count"])
    except (Passkey.DoesNotExist, WebAuthnException, ValueError, TypeError) as error:
        raise DomainError("Authentification passkey invalide.", 400) from error
    login(request, passkey.user, backend="django.contrib.auth.backends.ModelBackend")
    return Response(tokens(passkey.user))
