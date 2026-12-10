from django.db import models
from rest_framework.authtoken.models import Token


class TokenLabel(models.Model):
    """A human-readable name for a user's API token"""
    token = models.OneToOneField(Token, on_delete=models.CASCADE)
    label = models.CharField(max_length=200, default='API token')
    # True when the token is created from the portal page. Those tokens
    # expire after settings.TOKEN_EXPIRE_DAYS. A token created elsewhere
    # (for example from the Django admin) has no such label and does not
    # expire
    portal_created = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Token label'
        verbose_name_plural = 'Token labels'

    def __str__(self):
        return self.label
