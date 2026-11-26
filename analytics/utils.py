import re
import requests
from datetime import datetime, timedelta
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

def get_device_type(user_agent):
    """
    Détermine le type d'appareil basé sur le user agent
    """
    user_agent = user_agent.lower()
    
    # Détecter les mobiles
    mobile_patterns = [
        r'mobile', r'android', r'iphone', r'ipod', r'blackberry', 
        r'windows phone', r'palm', r'symbian'
    ]
    
    # Détecter les tablettes
    tablet_patterns = [
        r'ipad', r'tablet', r'kindle', r'playbook', r'nexus (?:[0-9]+)'
    ]
    
    for pattern in tablet_patterns:
        if re.search(pattern, user_agent):
            return 'tablet'
    
    for pattern in mobile_patterns:
        if re.search(pattern, user_agent):
            return 'mobile'
    
    return 'desktop'


def get_location_from_ip(ip_address):
    """
    Obtient la géolocalisation à partir de l'adresse IP
    Utilise ipapi.co (gratuit, 1000 requêtes/jour)
    """
    if ip_address in ['127.0.0.1', '::1'] or ip_address.startswith('192.168.'):
        return {'country': 'Local', 'city': 'Local'}
    
    try:
        response = requests.get(
            f'https://ipapi.co/{ip_address}/json/',
            timeout=5
        )
        if response.status_code == 200:
            data = response.json()
            return {
                'country': data.get('country_name', 'Inconnu'),
                'city': data.get('city', 'Inconnu')
            }
    except requests.RequestException:
        pass
    
    return None


def calculate_monthly_stats():
    """
    Calcule les statistiques mensuelles à partir des données journalières
    """
    from .models import DailyStats, MonthlyStats
    from django.db.models import Sum, Avg
    from datetime import datetime
    
    current_month = datetime.now().month
    current_year = datetime.now().year
    
    # Obtenir les statistiques du mois actuel
    monthly_data = DailyStats.objects.filter(
        date__month=current_month,
        date__year=current_year
    ).aggregate(
        total_unique=Sum('unique_visitors'),
        total_visits=Sum('total_visits'),
        total_mobile=Sum('mobile_visits'),
        total_desktop=Sum('desktop_visits'),
        total_tablet=Sum('tablet_visits'),
        avg_time=Avg('average_time_spent')
    )
    
    if monthly_data['total_visits']:
        total_visits = monthly_data['total_visits']
        mobile_percentage = (monthly_data['total_mobile'] or 0) / total_visits * 100
        desktop_percentage = (monthly_data['total_desktop'] or 0) / total_visits * 100
        tablet_percentage = (monthly_data['total_tablet'] or 0) / total_visits * 100
        
        # Créer ou mettre à jour les statistiques mensuelles
        monthly_stats, created = MonthlyStats.objects.get_or_create(
            year=current_year,
            month=current_month,
            defaults={
                'unique_visitors': monthly_data['total_unique'] or 0,
                'total_visits': total_visits,
                'mobile_percentage': mobile_percentage,
                'desktop_percentage': desktop_percentage,
                'tablet_percentage': tablet_percentage,
                'average_time_spent': monthly_data['avg_time'] or 0
            }
        )
        
        if not created:
            monthly_stats.unique_visitors = monthly_data['total_unique'] or 0
            monthly_stats.total_visits = total_visits
            monthly_stats.mobile_percentage = mobile_percentage
            monthly_stats.desktop_percentage = desktop_percentage
            monthly_stats.tablet_percentage = tablet_percentage
            monthly_stats.average_time_spent = monthly_data['avg_time'] or 0
            monthly_stats.save()
        
        return monthly_stats
    
    return None



# API FBI : 


CACHE_KEY_TOKEN = "ffbb_api_token"
CACHE_KEY_CLUB_ID = "ffbb_club_internal_id"
CACHE_KEY_HOME_MATCHES = "ffbb_upcoming_home_matches_data"


def _get_ffbb_token() -> str:
    cached_token = cache.get(CACHE_KEY_TOKEN)
    if cached_token:
        return cached_token

    resp = requests.post(
        f"{settings.FFBB_API_BASE_URL}/authentication.ws",
        json={
            "userName": settings.FFBB_API_USERNAME,
            "password": settings.FFBB_API_PASSWORD,
        },
        timeout=15,
    )
    resp.raise_for_status()
    token = resp.text.strip().strip('"')

    # Token FFBB valable 1h -> mis en cache 50 min
    cache.set(CACHE_KEY_TOKEN, token, timeout=50 * 60)
    return token


def _get_ffbb_headers(token: str) -> dict:
    return {
        "Authorization": f"Basic {token}",
        "Accept": "application/json",
    }


def _get_ffbb_club_id(headers: dict) -> int:
    cached_id = cache.get(CACHE_KEY_CLUB_ID)
    if cached_id:
        return cached_id

    resp = requests.get(
        f"{settings.FFBB_API_BASE_URL}/organisme/getOrganisme.ws",
        headers=headers,
        params={"code": settings.FFBB_API_USERNAME},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data:
        raise ValueError(f"Organisme introuvable pour {settings.FFBB_API_USERNAME}")

    club_id = int(data[0]["id"])
    cache.set(CACHE_KEY_CLUB_ID, club_id, timeout=24 * 3600)
    return club_id


def _format_horaire(horaire_raw) -> tuple[str, int]:
    """Convertit un entier FFBB (ex: 1800 ou 930) en ('18h00', 1800)."""
    if not horaire_raw:
        return "À définir", 9999
    try:
        val = int(horaire_raw)
        return f"{val // 100:02d}h{val % 100:02d}", val
    except (ValueError, TypeError):
        return "À définir", 9999


def get_cached_home_matches(days: int = 21) -> dict:
    """
    Lit uniquement les matchs déjà synchronisés (aucun appel API).
    Filtre dynamiquement pour ne garder que ceux entre aujourd'hui et +21 jours.
    """
    cached_data = cache.get(CACHE_KEY_HOME_MATCHES)
    if not cached_data:
        return {"matches": [], "updated_at": None}

    today = timezone.localdate()
    limit_date = today + timedelta(days=days)

    valid_matches = [
        m for m in cached_data.get("matches", [])
        if today <= m["date"] <= limit_date
    ]

    return {
        "matches": valid_matches,
        "updated_at": cached_data.get("updated_at"),
    }


def sync_upcoming_home_matches(days: int = 21) -> dict:
    """
    Appelle l'API FFBB et enregistre les matchs à domicile des 3 prochaines semaines.
    Exécuté uniquement lors d'un clic sur le bouton Synchroniser.
    """
    token = _get_ffbb_token()
    headers = _get_ffbb_headers(token)
    id_club = _get_ffbb_club_id(headers)

    resp_eng = requests.get(
        f"{settings.FFBB_API_BASE_URL}/competition/getEngagementsParOrganisme.ws",
        headers=headers,
        params={"idOrganisme": id_club},
        timeout=15,
    )
    resp_eng.raise_for_status()
    poules_ids = {e["idPoule"] for e in resp_eng.json() if e.get("idPoule")}

    today = timezone.localdate()
    limit_date = today + timedelta(days=days)

    matchs_domicile = []
    seen_match_ids = set()

    for id_poule in poules_ids:
        resp_m = requests.get(
            f"{settings.FFBB_API_BASE_URL}/competition/getRencontresParPoule.ws",
            headers=headers,
            params={"idPoule": id_poule},
            timeout=15,
        )
        if resp_m.status_code != 200:
            continue

        for m in resp_m.json():
            match_id = m.get("id")
            if not match_id or match_id in seen_match_ids:
                continue

            # Uniquement à domicile (idOrganismeEquipe1 == id_club)
            if str(m.get("idOrganismeEquipe1")) != str(id_club):
                continue

            date_str = m.get("date")
            if not date_str:
                continue
            try:
                match_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            except ValueError:
                continue

            if not (today <= match_date <= limit_date):
                continue

            seen_match_ids.add(match_id)
            horaire_str, horaire_sort = _format_horaire(m.get("horaire"))
            salle_info = m.get("salle") or {}

            matchs_domicile.append({
                "id": match_id,
                "numero": m.get("numero") or "-",
                "date": match_date,
                "horaire": horaire_str,
                "horaire_sort": horaire_sort,
                "equipe_domicile": m.get("nomEquipe1") or "Alloeu Basket Club",
                "equipe_exterieure": m.get("nomEquipe2") or "Adversaire",
                "salle": salle_info.get("libelle") or "Salle habituelle",
            })

    matchs_domicile.sort(key=lambda x: (x["date"], x["horaire_sort"]))

    result = {
        "matches": matchs_domicile,
        "updated_at": timezone.localtime(),
    }

    # Conservé jusqu'à la prochaine synchronisation manuelle
    cache.set(CACHE_KEY_HOME_MATCHES, result, timeout=None)
    return result