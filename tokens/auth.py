from django.utils import timezone
from knox.auth import TokenAuthentication as KnoxTokenAuthentication


def touch_last_used(token):
    """Record the token as used now, so the portal page can show its last use"""
    token.last_used = timezone.now()
    token.save(update_fields=['last_used'])


class TokenAuthentication(KnoxTokenAuthentication):
    """Knox token authentication that also records the last use of the token.

    The expiry of the portal tokens (settings.TOKEN_EXPIRE_DAYS) and the
    rejection of the tokens of a deactivated user are handled by knox
    itself
    """

    def validate_user(self, auth_token):
        user, token = super().validate_user(auth_token)
        touch_last_used(token)
        return user, token
