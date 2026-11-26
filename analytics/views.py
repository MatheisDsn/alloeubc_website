from django.shortcuts import render, redirect
from .utils import get_cached_home_matches, sync_upcoming_home_matches


def planning_domicile_view(request):
    # Synchronisation déclenchée uniquement par le clic sur le bouton (POST)
    if request.method == "POST":
        try:
            data = sync_upcoming_home_matches(days=21)
            request.session["ffbb_sync_success"] = (
                f"Synchronisation terminée ({len(data['matches'])} match(s) à domicile trouvé(s))."
            )
        except Exception as exc:
            request.session["ffbb_sync_error"] = (
                f"Impossible de contacter l'API FFBB pour le moment : {exc}"
            )
        return redirect(request.path)

    # Affichage simple (GET) : aucun appel à l'API FFBB
    data = get_cached_home_matches(days=21)
    success_message = request.session.pop("ffbb_sync_success", None)
    error_message = request.session.pop("ffbb_sync_error", None)

    response = render(request, "analytics/planning_domicile.html", {
        "matches": data["matches"],
        "updated_at": data["updated_at"],
        "success_message": success_message,
        "error_message": error_message,
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response