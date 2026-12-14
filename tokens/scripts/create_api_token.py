"""Create an API token for a user and print the key.

Usage:
    python manage.py runscript create_api_token --script-args username=<username> [label=<label>]

runscript cannot pass dash-prefixed arguments, so each argument carries
its own name in a name=value form.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import CommandError

from tokens.models import AuthToken


def run(*args):
    # runscript passes the arguments after --script-args to run(),
    # each one in a name=value form
    options = {}
    for arg in args:
        name, sep, value = arg.partition('=')
        if not sep or not value or name not in ('username', 'label'):
            raise CommandError(
                "each argument must be username=<name> or label=<text> (got '{}')".format(arg))
        options[name] = value
    if 'username' not in options:
        raise CommandError("the argument username=<name> is required")

    user = get_user_model().objects.get(username=options['username'])
    token, key = AuthToken.objects.create(user=user, label=options.get('label', 'API token'))
    # The key is only printed once: the database stores the hash of
    # the key (token.digest), the key itself cannot be read back
    print(key)
