from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils.translation import gettext as _
from tokens.models import AuthToken
import jobstats.mcp as jobstats_mcp


@login_required
def api_tokens(request):
    new_token_key = None
    if request.method == 'POST':
        if request.POST.get('action') == 'create':
            label = request.POST.get('label', '').strip()[:200] or _('API token')
            # The expiry date is set so only the tokens created from this
            # page expire, after settings.TOKEN_EXPIRE_DAYS. A token
            # created elsewhere (for example from the Django admin) has
            # no expiry date and does not expire
            token, new_token_key = AuthToken.objects.create(
                user=request.user,
                expiry=timedelta(days=settings.TOKEN_EXPIRE_DAYS),
                label=label,
                portal_created=True)
        elif request.POST.get('action') == 'delete':
            AuthToken.objects.filter(
                digest=request.POST.get('token_digest'),
                user=request.user).delete()

    tokens = [
        {
            'token_digest': token.digest,
            'label': token.label,
            'created': token.created,
            'last_used': token.last_used,
            'expires': token.expiry,
        }
        for token in AuthToken.objects.filter(user=request.user).order_by(
            # The most recently used token comes first. A token that was
            # never used has no last use date and comes last, the newest
            # of those first
            F('last_used').desc(nulls_last=True), '-created')
    ]

    context = {
        'tokens': tokens,
        'new_token_key': new_token_key,
        # The same list of tools as the tools/list method of the MCP
        # endpoint, that depends on the installed exporters and on the
        # user (the staff tools are only listed to a staff user)
        'mcp_tools': [{'name': tool.name, 'description': tool.description}
                      for tool in jobstats_mcp._tools(request.user)],
    }
    return render(request, 'tokens/tokens.html', context)
