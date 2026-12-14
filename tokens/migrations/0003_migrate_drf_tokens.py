from django.db import migrations


def migrate_tokens(apps, schema_editor):
    """Move the DRF tokens to the knox model, keeping the existing keys valid.

    The key is not stored anymore: only its hash (the digest) is stored,
    like for the tokens created after this migration.
    """
    from knox.crypto import hash_token

    Token = apps.get_model('tokens', 'Token')
    TokenInfo = apps.get_model('tokens', 'TokenInfo')
    AuthToken = apps.get_model('tokens', 'AuthToken')
    infos = {info.token_id: info for info in TokenInfo.objects.all()}
    for old in Token.objects.all():
        info = infos.get(old.pk)
        AuthToken(
            digest=hash_token(old.key),
            token_key=old.key[:15],
            user=old.user,
            created=old.created,
            expiry=info.expires if info else None,
            label=info.label if info else 'API token',
            portal_created=info.portal_created if info else False,
            last_used=info.last_used if info else None,
        ).save()


def reverse_migrate(apps, schema_editor):
    # The old keys cannot be recovered from their hash, so the data stays
    # in the new model
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('tokens', '0002_authtoken'),
    ]

    operations = [
        migrations.RunPython(migrate_tokens, reverse_migrate),
    ]
