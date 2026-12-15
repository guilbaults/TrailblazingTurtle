from django.urls import path
from . import views

urlpatterns = [
    path('', views.api_tokens, name='api_tokens'),
]
