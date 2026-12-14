from django import forms
from django.contrib import admin, messages

from knox.models import get_digest_token
from knox.settings import CONSTANTS

from tokens.models import AuthToken


class AuthTokenCreateForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.token = None

    class Meta:
        model = AuthToken
        fields = ['user', 'expiry', 'label']

    def save(self, commit=True):
        obj = super().save(commit=False)
        digest, token = get_digest_token()
        obj.digest = digest
        obj.token_key = token[:CONSTANTS.TOKEN_KEY_LENGTH]
        self.token = token
        if commit:
            obj.save()
            obj.save_m2m()
        return obj


@admin.register(AuthToken)
class AuthTokenAdmin(admin.ModelAdmin):
    add_form = AuthTokenCreateForm
    list_display = ['user', 'label', 'created', 'expiry', 'last_used']
    list_filter = ['user', 'portal_created']
    search_fields = ['user__username', 'token_key']
    readonly_fields = ['created']
    raw_id_fields = ['user']

    def get_form(self, request, obj=None, **kwargs):
        if obj is not None:
            # The digest is the primary key: it identifies the token in
            # the URL, and it is not a field to show or edit
            kwargs['fields'] = ['user', 'expiry', 'label', 'portal_created', 'last_used']
        return super().get_form(request, obj, **kwargs)

    def save_model(self, request, obj, form, change):
        if not change:
            # The key is hashed in the database and is only shown once,
            # right after creation
            self.message_user(request, 'TOKEN ' + form.token, messages.INFO)
        super().save_model(request, obj, form, change)
