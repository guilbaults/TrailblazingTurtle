from django.db import models
from knox.models import AbstractAuthToken


class AuthToken(AbstractAuthToken):
    """The portal API token: the knox token model (the key is only stored
    as a hash, in the digest field), with the portal information stored on
    the token itself: its label, where it was created and its last use"""
    label = models.CharField(max_length=200, default='API token')
    # True when the token is created from the portal page. Those tokens
    # expire after settings.TOKEN_EXPIRE_DAYS. A token created elsewhere
    # (for example from the Django admin) has no expiry date and does not
    # expire
    portal_created = models.BooleanField(default=False)
    # When the token was last used (updated on every authenticated
    # request, both on the REST API and the MCP endpoint). None if the
    # token was never used
    last_used = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Token'
        verbose_name_plural = 'Tokens'
