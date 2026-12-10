from django.contrib import admin
from rest_framework.authtoken.models import Token
from tokens.models import TokenLabel


@admin.register(Token)
class TokenAdmin(admin.ModelAdmin):
    list_display = ['key_preview', 'user', 'label', 'created']
    list_filter = ['user']
    search_fields = ['user__username']
    readonly_fields = ['key', 'created']

    def key_preview(self, obj):
        return obj.key[:8] + '…'
    key_preview.short_description = 'Key'

    def label(self, obj):
        try:
            return obj.tokenlabel.label
        except TokenLabel.DoesNotExist:
            return None
    label.short_description = 'Label'


@admin.register(TokenLabel)
class TokenLabelAdmin(admin.ModelAdmin):
    list_display = ['label', 'token']
    search_fields = ['token__user__username']
