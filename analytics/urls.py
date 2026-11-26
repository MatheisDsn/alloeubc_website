from django.urls import path
from . import views

app_name = "analytics"

urlpatterns = [
    path("planning-salle-7k9m/", views.planning_domicile_view, name="planning_domicile"),
]