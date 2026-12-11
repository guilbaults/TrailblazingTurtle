from django.conf import settings
from django.db import models
from rest_framework.authtoken.models import Token as DrfToken


class Token(DrfToken):
    """An API token for the portal: the DRF stock token model, with the user
    as a foreign key so that a user can have several tokens

    rest_framework.authtoken is not in INSTALLED_APPS, the stock model is
    abstract: this class is the concrete table behind it
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='auth_token',
        on_delete=models.CASCADE, verbose_name='User')

    class Meta(DrfToken.Meta):
        abstract = False


class TokenInfo(models.Model):
    """Portal information about a user's API token: its label, where it
    was created, its expiry date and its last use"""
    token = models.OneToOneField(Token, on_delete=models.CASCADE)
    label = models.CharField(max_length=200, default='API token')
    # True when the token is created from the portal page. Those tokens
    # expire after settings.TOKEN_EXPIRE_DAYS. A token created elsewhere
    # (for example from the Django admin) is not marked and does not
    # expire
    portal_created = models.BooleanField(default=False)
    # When the token expires. Portal page tokens are set to
    # settings.TOKEN_EXPIRE_DAYS after their creation. A None date means
    # the token does not expire
    expires = models.DateTimeField(null=True, blank=True)
    # When the token was last used (updated on every authenticated
    # request, both on the REST API and the MCP endpoint). None if the
    # token was never used
    last_used = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Token info'
        verbose_name_plural = 'Token info'

    def __str__(self):
        return self.label
