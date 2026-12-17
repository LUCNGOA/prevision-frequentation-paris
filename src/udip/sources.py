"""Registre documenté des sources de données (chargé dans ref.data_sources)."""
from __future__ import annotations

from dataclasses import asdict, dataclass

PARIS_ODS = "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets"
PARIS_CENTER = (48.8566, 2.3522)  # Hôtel de Ville — point de référence météo et distance au centre


@dataclass(frozen=True)
class Source:
    source_id: str
    name: str
    provider: str
    url: str
    format: str
    update_frequency: str
    granularity: str
    acquisition_method: str
    license: str
    limitations: str
    history_available: str
    is_synthetic: bool = False

    def row(self) -> dict[str, object]:
        return asdict(self)


SOURCES: dict[str, Source] = {s.source_id: s for s in [
    Source("paris_bike_counts_live", "Comptage vélo – données compteurs (13 mois glissants)", "Ville de Paris",
           f"{PARIS_ODS}/comptage-velo-donnees-compteurs", "CSV (export API Opendatasoft v2.1, agrégé par jour)",
           "quotidienne (avec quelques jours de retard)", "compteur × heure (agrégé en compteur × jour, heure de Paris)",
           "API REST, requête incrémentale (date >= dernier jour chargé - 3 j)", "ODbL",
           "Comptage vélo uniquement (pas piétons, pas audience) ; pannes de capteurs ; fenêtre glissante de 13 mois.",
           "13 derniers mois"),
    Source("paris_bike_counts_archive", "Comptage vélo – historique annuel", "Ville de Paris",
           f"{PARIS_ODS}/comptage-velo-historique-donnees-compteurs", "ZIP contenant un CSV horaire (latin-1)",
           "annuelle (archive publiée en début d'année suivante)", "compteur × heure",
           "téléchargement des pièces jointes annuelles, lecture en flux et agrégation journalière", "ODbL",
           "Fichiers volumineux (~2 Go décompressés/an) ; identifiants parfois modifiés lors du remplacement d'un capteur.",
           "2016 à l'année précédente"),
    Source("paris_bike_counters", "Comptage vélo – compteurs (métadonnées)", "Ville de Paris",
           f"{PARIS_ODS}/comptage-velo-compteurs", "JSON (API Opendatasoft v2.1)", "à chaque modification",
           "un enregistrement par compteur (canal/sens)", "API REST, instantané complet", "ODbL",
           "Ne contient que les compteurs actuellement publiés.", "instantané courant"),
    Source("open_meteo_historical_forecast", "Open-Meteo – prévisions archivées", "Open-Meteo",
           "https://historical-forecast-api.open-meteo.com/v1/forecast", "JSON", "quotidienne", "ville × jour",
           "API REST sans clé (point Hôtel de Ville)", "CC BY 4.0",
           "Prévision archivée à courte échéance : plus précise qu'une prévision à J+7 réellement disponible "
           "(biais optimiste du backtest pour les horizons lointains). Quota gratuit ~10 000 appels/jour.",
           "depuis 2022"),
    Source("open_meteo_forecast", "Open-Meteo – prévision 7 jours", "Open-Meteo",
           "https://api.open-meteo.com/v1/forecast", "JSON", "toutes les heures (une capture par jour)", "ville × jour",
           "API REST sans clé ; capture quotidienne datée (issued_on)", "CC BY 4.0",
           "Prévision : incertitude croissante avec l'horizon.", "à partir de la première capture"),
    Source("gouv_jours_feries", "Jours fériés en métropole", "Etalab / DINUM (api.gouv.fr)",
           "https://calendrier.api.gouv.fr/jours-feries/metropole", "JSON", "annuelle", "jour",
           "API REST par année", "Licence Ouverte 2.0", "Métropole uniquement.", "20 ans passés à 5 ans futurs"),
    Source("education_school_holidays", "Calendrier scolaire (zone C, Paris)", "Ministère de l'Éducation nationale",
           "https://data.education.gouv.fr/api/explore/v2.1/catalog/datasets/fr-en-calendrier-scolaire",
           "JSON (API Opendatasoft v2.1)", "annuelle", "période de vacances", "API REST filtrée location=Paris",
           "Licence Ouverte 2.0", "Dates publiées quelques années à l'avance seulement.", "depuis 2017-2018"),
    Source("paris_events", "Que faire à Paris ?", "Ville de Paris", f"{PARIS_ODS}/que-faire-a-paris-",
           "JSON (API Opendatasoft v2.1)", "quotidienne", "événement (dates, coordonnées)",
           "API REST, instantané quotidien accumulé (upsert par identifiant)", "ODbL",
           "Ne liste que les événements en cours/à venir : pas d'historique rétroactif. "
           "Couverture hétérogène (agenda culturel, pas les manifestations ni grands événements sportifs).",
           "accumulé à partir de la première ingestion"),
    Source("paris_arrondissements", "Arrondissements de Paris", "Ville de Paris", f"{PARIS_ODS}/arrondissements",
           "GeoJSON", "rare", "polygone par arrondissement", "export GeoJSON", "ODbL", "—", "référentiel courant"),
    Source("idfm_stations", "Emplacement des gares d'Île-de-France", "Île-de-France Mobilités",
           "https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets/emplacement-des-gares-idf",
           "JSON (API Opendatasoft v2.1)", "mensuelle", "point d'arrêt (gare/station, par ligne)",
           "API REST, export complet", "ODbL", "Une ligne par couple station × ligne (dédoublonné par nom).",
           "référentiel courant"),
    Source("velib_stations", "Vélib' Métropole – stations (GBFS)", "Vélib' Métropole / Smovengo",
           "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole/station_information.json",
           "JSON (GBFS)", "temps réel (référentiel des stations)", "station", "GET instantané",
           "Licence Ouverte 2.0 (selon la fiche data.gouv.fr)", "Utilisé comme indicateur de densité urbaine (POI).",
           "référentiel courant"),
    Source("paris_bike_counts_snapshot", "Instantané figé des comptages (v0 du projet)", "Ville de Paris (copie locale)",
           "legacy/data/passages_quotidiens.csv", "CSV", "figé (13/12/2026)", "compteur × jour (jour UTC)",
           "fichier versionné dans le dépôt, utilisé uniquement en secours hors ligne", "ODbL",
           "Agrégation par jour UTC (décalage d'1-2 h avec le jour de Paris) ; 16/11/2025 → 13/12/2026.",
           "13 mois"),
    Source("synthetic_demo", "Données SYNTHÉTIQUES de démonstration", "UDIP (générateur interne)",
           "src/udip/connectors/synthetic.py", "généré", "à la demande", "site × jour",
           "générateur pseudo-aléatoire à graine fixe", "—",
           "DONNÉES FICTIVES : uniquement pour tests et démonstration hors ligne. Aucune valeur réelle.",
           "paramétrable", is_synthetic=True),
]}
