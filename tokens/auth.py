from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import TokenAuthentication

from tokens.models import Token, TokenInfo


def is_expired(token):
    """Return True if the portal token is past its expiry date.

    Only the tokens that are created from the portal page expire: they are
    the ones that have a TokenInfo with an expires date. A token that was
    created elsewhere (for example from the Django admin, by a jobscript
    workflow) has no such date, and stays valid without limit.
    """
    token_info = TokenInfo.objects.filter(token=token).first()
    if token_info is None or token_info.expires is None:
        return False
    return timezone.now() > token_info.expires


def touch_last_used(token):
    """Record the token as used now, so the portal page can show its last use

    The date is stored on the TokenInfo, a 1:1 extension of the token:
    the DRF stock Token model has no field we can update, and the TokenInfo
    row is created on the fly when it does not exist yet.
    """
    TokenInfo.objects.update_or_create(token=token, defaults={'last_used': timezone.now()})


class ExpiringTokenAuthentication(TokenAuthentication):
    """TokenAuthentication that expires the portal tokens after settings.TOKEN_EXPIRE_DAYS"""

    model = Token

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        if is_expired(token):
            raise exceptions.AuthenticationFailed('Token expired')
        touch_last_used(token)
        return (user, token)
