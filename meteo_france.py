"""Client de l'API Données climatologiques de Météo-France."""
import base64
import gzip
import io
import json
import math
import re
import time

import pandas as pd
import requests

API = "https://public-api.meteofrance.fr/public/DPClim/v1"
TOKEN_URL = "https://portail-api.meteofrance.fr/token"
API_KEY = "api_key"
ACCESS_TOKEN = "access_token"
APPLICATION_ID = "application_id"


class MeteoFranceError(ValueError):
    pass


class MeteoFranceAuth:
    """Conserve le jeton OAuth en mémoire et le renouvelle à la demande."""
    def __init__(self, mode, value):
        self.mode = mode
        self._value = value.strip()
        self._token = ""
        self._renew_at = 0.0

    def matches(self, mode, value):
        return self.mode == mode and self._value == value.strip()

    def headers(self, session, force_refresh=False):
        if not self._value:
            raise MeteoFranceError("Renseigne l’identifiant d’accès Météo-France correspondant au mode sélectionné.")
        if self.mode == API_KEY:
            key = self._header_value(self._value)
            if _has_incomplete_jwt(key):
                raise MeteoFranceError(
                    "La clé API est incomplète. Copie les trois segments du jeton, séparés par deux points."
                )
            return {"apikey": key}
        if self.mode == ACCESS_TOKEN:
            token = self._remove_prefix(self._value, "Bearer ")
            return {"Authorization": f"Bearer {self._header_value(token)}"}
        if self.mode != APPLICATION_ID:
            raise MeteoFranceError("Mode d’accès Météo-France inconnu.")
        if force_refresh or not self._token or time.monotonic() >= self._renew_at:
            self._refresh_token(session)
        return {"Authorization": f"Bearer {self._token}"}

    @staticmethod
    def _remove_prefix(value, prefix):
        return value[len(prefix):].strip() if value.lower().startswith(prefix.lower()) else value

    @staticmethod
    def _header_value(value):
        if not re.fullmatch(r"[!-~]+", value):
            raise MeteoFranceError("L’identifiant d’accès contient un espace ou un caractère invalide. Copie uniquement sa valeur.")
        return value

    def _refresh_token(self, session):
        app_id = self._header_value(self._remove_prefix(self._value, "Basic "))
        try:
            response = session.post(
                TOKEN_URL, data={"grant_type": "client_credentials"},
                headers={"Authorization": f"Basic {app_id}", "Accept": "application/json"},
                timeout=(8, 20), allow_redirects=False,
            )
        except requests.RequestException:
            raise MeteoFranceError("Le serveur de jetons OAuth2 de Météo-France est injoignable.") from None
        if response.status_code in (400, 401, 403):
            raise MeteoFranceError(
                f"Identifiant d’application refusé par le serveur OAuth2 (HTTP {response.status_code}). "
                "Vérifie la valeur qui suit « Basic » dans la commande du portail."
            )
        if response.status_code != 200:
            raise MeteoFranceError(f"Le serveur de jetons OAuth2 a renvoyé HTTP {response.status_code}.")
        try:
            data = response.json()
            token = data["access_token"]
            lifetime = float(data["expires_in"])
            if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
                raise ValueError
            if not math.isfinite(lifetime) or lifetime <= 0:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise MeteoFranceError("Le serveur OAuth2 a renvoyé un jeton ou une durée de validité inexploitable.") from None
        self._token = token
        self._renew_at = time.monotonic() + lifetime - min(30, lifetime / 2)


def _has_incomplete_jwt(key):
    parts = key.split(".")
    if not key.startswith("eyJ") or (len(parts) == 3 and all(parts)):
        return False
    header = parts[0]
    try:
        decoded = json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))
    except ValueError:
        return False
    return isinstance(decoded, dict) and "alg" in decoded


def _gateway_code(response):
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    fault = payload.get("fault")
    code = str((fault if isinstance(fault, dict) else payload).get("code", ""))
    return code if re.fullmatch(r"90[0-9]{4}", code) else ""


def _get(session, auth, endpoint, **params):
    try:
        response = session.get(
            f"{API}/{endpoint}", params=params, headers=auth.headers(session),
            timeout=(8, 30), allow_redirects=False,
        )
        if response.status_code == 401 and auth.mode == APPLICATION_ID:
            response = session.get(
                f"{API}/{endpoint}", params=params, headers=auth.headers(session, force_refresh=True),
                timeout=(8, 30), allow_redirects=False,
            )
    except requests.RequestException:
        raise MeteoFranceError("L’API Météo-France est injoignable ou a dépassé le délai de réponse.") from None

    status = response.status_code
    if status == 401:
        code = _gateway_code(response)
        if auth.mode == API_KEY:
            detail = "Vérifie que la clé API est complète, encore valide et générée pour l’application abonnée à DonneesPubliquesClimatologie."
        else:
            detail = "Vérifie la validité du jeton OAuth2 et l’application qui l’a émis."
        detail = {
            "900902": "La passerelle Météo-France n’a reconnu aucun identifiant dans la requête.",
            "900903": "L’identifiant Météo-France a expiré.",
            "900905": "La passerelle Météo-France refuse le type d’identifiant pour cette requête.",
        }.get(code, detail)
        reference = f"HTTP 401, code Météo-France {code}" if code else "HTTP 401"
        raise MeteoFranceError(f"Authentification refusée ({reference}). {detail}")
    if status == 403:
        raise MeteoFranceError(
            "Accès interdit (HTTP 403). Sur le portail, vérifie que l’application qui a produit "
            "l’identifiant est bien abonnée à DonneesPubliquesClimatologie."
        )
    if status == 400:
        raise MeteoFranceError("Requête refusée (HTTP 400). Vérifie le code station, la période et la disponibilité des derniers relevés.")
    if status == 429:
        raise MeteoFranceError("Quota Météo-France atteint (HTTP 429). Attends avant de relancer la demande.")
    if status >= 300:
        raise MeteoFranceError(f"L’API Météo-France a renvoyé HTTP {status} sur {endpoint}.")
    return response


def check_access(auth, station):
    """Vérifie l'accès aux métadonnées de la station sélectionnée."""
    with requests.Session() as session:
        response = _get(session, auth, "information-station", **{"id-station": station})
    try:
        metadata = response.json()
    except ValueError:
        raise MeteoFranceError("Les métadonnées de la station sont illisibles.") from None
    if response.status_code != 200 or not isinstance(metadata, list) or not any(
        isinstance(entry, dict) and str(entry.get("id", "")).zfill(8) == station
        for entry in metadata
    ):
        raise MeteoFranceError(f"L’API n’a pas renvoyé les métadonnées de la station {station}.")


def fetch_hourly(auth, station, start, end):
    """Commande les bornes UTC incluses, en lots de six mois calendaires au maximum."""
    if not re.fullmatch(r"[0-9]{8}", station):
        raise MeteoFranceError("L’identifiant Météo-France doit contenir 8 chiffres.")

    if isinstance(auth, str):
        auth = MeteoFranceAuth(API_KEY, auth)
    frames = []
    with requests.Session() as session:
        cursor = start
        while cursor <= end:
            last = min(end, cursor + pd.DateOffset(months=6) - pd.Timedelta(hours=1))
            answer = _get(session, auth, "commande-station/horaire", **{
                "id-station": station,
                "date-deb-periode": cursor.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "date-fin-periode": last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
            try:
                order_id = str(answer.json()["elaboreProduitAvecDemandeResponse"]["return"])
                if not order_id.isdecimal():
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise MeteoFranceError("L’API n’a pas renvoyé un numéro de commande exploitable.") from None

            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                time.sleep(3)
                download = _get(session, auth, "commande/fichier", **{"id-cmde": order_id})
                if download.status_code in (200, 201) and download.content:
                    frames.append(parse_hourly_csv(download.content))
                    break
                if download.status_code not in (200, 201, 202, 204):
                    raise MeteoFranceError(f"Réponse inattendue pour la commande météo (HTTP {download.status_code}).")
            else:
                raise MeteoFranceError("La préparation du CSV a dépassé deux minutes. Relance la récupération.")

            cursor = last + pd.Timedelta(hours=1)

    data = pd.concat(frames).sort_index()
    if data.index.has_duplicates:
        raise MeteoFranceError("Plusieurs relevés portent le même horodatage UTC.")
    return data.loc[start:end]


def parse_hourly_csv(payload):
    if payload.startswith(b"\x1f\x8b"):
        payload = gzip.decompress(payload)
    try:
        csv_text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        csv_text = payload.decode("cp1252")
    try:
        data = pd.read_csv(io.StringIO(csv_text), sep=";", dtype=str, keep_default_na=False)
    except (pd.errors.ParserError, pd.errors.EmptyDataError):
        raise MeteoFranceError("Le CSV horaire retourné par Météo-France est illisible.") from None
    data.columns = data.columns.str.strip().str.upper()
    date_column = next((name for name in ("AAAAMMJJHH", "DATE") if name in data), None)
    if date_column is None or data.empty:
        raise MeteoFranceError("Le CSV Météo-France ne contient aucun relevé horaire daté.")

    labels = data.pop(date_column).str.strip()
    compact = labels.str.fullmatch(r"[0-9]{10}")
    if compact.all():
        timestamps = pd.to_datetime(labels, format="%Y%m%d%H", utc=True, errors="coerce")
    else:
        labels.loc[compact] = labels.loc[compact].str.replace(
            r"^(\d{4})(\d{2})(\d{2})(\d{2})$", r"\1-\2-\3T\4:00:00Z", regex=True,
        )
        timestamps = pd.to_datetime(labels, format="mixed", utc=True, errors="coerce")
    if timestamps.isna().any() or (timestamps != timestamps.dt.floor("h")).any():
        raise MeteoFranceError("Le CSV contient un horodatage invalide ou non horaire.")
    data.index = pd.DatetimeIndex(timestamps, name="fin_heure_utc")
    return data
