from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils.translation import gettext as _
from rest_framework.authtoken.models import Token
from tokens.models import TokenLabel


@login_required
def api_tokens(request):
    new_token_key = None
    if request.method == 'POST':
        if request.POST.get('action') == 'create':
            label = request.POST.get('label', '').strip()[:200] or _('API token')
            token = Token.objects.create(user=request.user)
            # portal_created marks the token as created from this page:
            # only those tokens expire after settings.TOKEN_EXPIRE_DAYS
            TokenLabel.objects.create(token=token, label=label, portal_created=True)
            # The key is only shown to the user once, right after creation
            new_token_key = token.key
        elif request.POST.get('action') == 'delete':
            token_label = TokenLabel.objects.filter(
                id=request.POST.get('tokenlabel_id'),
                token__user=request.user).first()
            if token_label:
                token_label.token.delete()

    tokens = []
    for token in Token.objects.filter(user=request.user).order_by('-created'):
        # A token created outside of the portal (for example from the admin)
        # does not have a label yet
        token_label, created = TokenLabel.objects.get_or_create(token=token)
        tokens.append({
            'tokenlabel_id': token_label.id,
            'label': token_label.label,
            'created': token.created,
            'key_last4': token.key[-4:],
        })

    context = {
        'tokens': tokens,
        'new_token_key': new_token_key,
    }
    return render(request, 'tokens/tokens.html', context)
