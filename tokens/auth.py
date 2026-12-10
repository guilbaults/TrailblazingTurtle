from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import TokenAuthentication

from tokens.models import TokenLabel


def is_expired(token):
    """Return True if the portal token is older than settings.TOKEN_EXPIRE_DAYS.

    Only the tokens that are created from the portal page expire: they are
    the ones that have a TokenLabel with portal_created. A token that was
    created elsewhere (for example from the Django admin, by a jobscript
    workflow) has no such label, and stays valid without limit.
    """
    if not TokenLabel.objects.filter(token=token, portal_created=True).exists():
        return False
    return timezone.now() - token.created > timedelta(days=settings.TOKEN_EXPIRE_DAYS)


class ExpiringTokenAuthentication(TokenAuthentication):
    """TokenAuthentication that expires the portal tokens after settings.TOKEN_EXPIRE_DAYS"""

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        if is_expired(token):
            raise exceptions.AuthenticationFailed('Token expired')
        return (user, token)
