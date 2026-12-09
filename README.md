# Analyse météo, DJU et export IES VE

L’application récupère et affiche les observations horaires de Météo-France. Elle exporte les séries en CSV et prépare un fichier météo pour ApacheSim dans IES VE. Orly – Athis-Mons (`91027002`, OMM `07149`, OACI `LFPO`) est sélectionné au démarrage.

## Lancement sous Windows

Décompresser le dossier et ouvrir PowerShell dans ce dossier. Utiliser Python 3.11 ou 3.12.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Sous macOS ou Linux, utiliser `python3 -m venv .venv` puis `.venv/bin/python` à la place du chemin Windows.

## Configurer l’accès Météo-France une fois

Sur le [portail Météo-France](https://portail-api.meteofrance.fr/web/fr/api/DonneesPubliquesClimatologie), abonner l’application à **DonneesPubliquesClimatologie v1**. Le bouton **Tester l’accès à l’API** demande les métadonnées de la station sélectionnée avant de commander ses relevés.

- **Clé API de longue durée.** Générer une fois une clé de type **API Key** dans le portail. Météo-France documente un maximum de trois ans, soit 94 608 000 secondes. Réutiliser la clé jusqu’à expiration ou révocation.
- **OAuth2 automatique.** Choisir **OAuth2 automatique** dans l’application et fournir la valeur après `Basic` dans la commande cURL de génération du portail, si elle est disponible. L’application utilise cette valeur pour obtenir un jeton via `client_credentials` et le renouvelle pendant l’utilisation. L’identifiant d’application reste valable tant que les identifiants de cette application sont actifs.
- **Jeton OAuth2 temporaire.** Si le portail a fourni un jeton via **Generate Token**, choisir **Jeton OAuth2**. La valeur peut être collée seule ou précédée de `Bearer`. Ce mode requiert de remplacer le jeton à son expiration.

Pour éviter de ressaisir l’identifiant à chaque lancement, créer le fichier `.streamlit/secrets.toml` à côté de `app.py` et renseigner l’une de ces lignes avec la valeur personnelle. Garder ce fichier sur le poste. Les mêmes noms sont acceptés comme variables d’environnement.

```toml
METEOFRANCE_API_KEY = "ta_clé_API"
# ou METEOFRANCE_APP_ID = "la_valeur_après_Basic"
```

Le choix par défaut privilégie l’identifiant d’application s’il est configuré. Un HTTP 401 indique un refus d’authentification. Un HTTP 403 indique un accès interdit et invite à vérifier l’abonnement. Un HTTP 400 lors de la commande invite à vérifier le poste et la période.

## Récupération et export

1. Choisir la station. **Nom ou code** ouvre directement le catalogue. En mode **Carte de France**, zoomer sur les groupes de marqueurs puis cliquer sur un poste. En mode **À partir d’une adresse**, rechercher une rue ou une commune, valider l’adresse trouvée puis choisir un des douze postes les plus proches à vol d’oiseau.
2. Configurer l’accès API ou saisir l’identifiant dans le champ masqué. Choisir une année civile ou les dates de la période. Cliquer sur **Récupérer les données et préparer les exports**.
3. Choisir une variable pour afficher sa courbe. Le graphique accepte le zoom, le survol et la navigation dans le temps. Le mode **Paramètre brut Météo-France** donne accès aux autres colonnes numériques de la réponse. Les heures manquantes apparaissent comme des interruptions de la courbe. Les abscisses indiquent les fins d’heure en heure locale standard.
4. Examiner la couverture et télécharger le CSV traité, le CSV brut ou le fichier annuel `.epw`. La section **DJU de chauffage** calcule les DJU météo et COSTIC à partir des extrêmes horaires Météo-France `TN` et `TX`, sur les journées ayant 24 paires valides.
5. Dans IES VE, placer le `.epw` dans le dossier météo du **Shared Content** utilisé par l’installation. Dans **ApLocate → Simulation Weather Data → ApacheSim**, cliquer sur **Select** et sélectionner le fichier. En France métropolitaine, le fichier utilise UTC+1 toute l’année.

## Catalogue des stations

Le catalogue embarqué rassemble 3 669 postes publics horaires de France métropolitaine, y compris les postes fermés qui figurent dans la source. Il est issu de l’extraction du 4 janvier 2025 réalisée par Salaheddine El Farissi à partir de l’API Météo-France, publiée sur [data.gouv.fr](https://www.data.gouv.fr/datasets/informations-sur-les-stations-meteo-france-metadonnees) sous Licence Ouverte 2.0. Les données horaires sont commandées directement à Météo-France au moment de la demande. La présence d’un poste sur la carte ne garantit pas la disponibilité de tous les paramètres et de toutes les années.

Les résultats d’adresse proviennent du [service de géocodage de la Géoplateforme IGN](https://ignf.github.io/cartes.gouv.fr-documentation/fr/guides-utilisateur/utiliser-les-services-de-la-geoplateforme/geocodage/). Le fond de carte utilise OpenStreetMap.

## Traitement des observations

- Le CSV traité indique la **fin de l’intervalle en UTC**. L’EPW utilise la date de début d’intervalle et un numéro d’heure de 1 à 24 avec minute 60. À Orly, le relevé du 1er janvier à 00:00 UTC correspond à l’intervalle local de 00:00 à 01:00 et à la ligne EPW du 1er janvier, heure 1. Le relevé du 31 décembre à 23:00 UTC correspond à la ligne locale du 31 décembre, heure 24. Le traitement suppose que le rayonnement horaire à l’heure H couvre l’intervalle précédent H−1 à H.
- Le fichier annuel contient 8 760 lignes par défaut. Pour une année bissextile, l’option de conservation du 29 février en produit 8 784. Vérifier la prise en charge de cette option par la version d’IES VE utilisée et la cohérence du calendrier d’occupation. Les CSV conservent le 29 février dans les deux cas.
- Le rayonnement global horizontal `GLO`, le diffus horizontal `DIF` et le direct `DIR` UTC sont convertis de J/cm² vers Wh/m² en multipliant par 10 000/3 600. Sur une heure, la valeur numérique en Wh/m² est égale à la puissance moyenne en W/m².
- Pour chaque heure, le calcul privilégie les données solaires de la station principale. Une station Météo-France de secours peut fournir les observations solaires aux heures où le global manque. Par exemple, Paris-Montsouris (`75114001`) mesure le global. Vérifier sa couverture et sa représentativité pour l’année choisie. Le CSV indique la station utilisée et la méthode de calcul du diffus et du direct.
- Par défaut, le direct normal est calculé à partir du global, du diffus et de la géométrie solaire du site. Le modèle d’Erbs estime les composantes manquantes si seul le global est disponible. L’option `DIR` permet d’utiliser une observation directe lorsque le plan de mesure est connu. Les heures entièrement nocturnes sans global sont complétées à zéro. Un global absent en journée reste vide.
- Une valeur marquée douteuse (code qualité 2) est écartée du traitement et conservée dans le CSV brut. Si nécessaire, le point de rosée ou l’humidité sont calculés par la relation de Magnus. La pression station est estimée à partir de la pression mer, de l’altitude et de la température lorsque `PSTAT` manque. Ces substitutions sont signalées dans le CSV. L’interpolation optionnelle comble uniquement des lacunes de trois heures consécutives au maximum entre deux observations, pour les variables météo hors rayonnement.
- L’export EPW requiert une année civile et des valeurs complètes de température, humidité, point de rosée, pression, vent et rayonnement. L’interface indique les variables et le nombre d’heures manquantes. La nébulosité totale, la visibilité et la pluie sont écrites lorsqu’elles sont présentes. Les autres champs EPW sont encodés avec les valeurs normalisées de donnée manquante.

## Modifications de l’authentification et de la carte

- `meteo_france.py` envoie la clé dans l’en-tête HTTP `apikey` ou le jeton dans `Authorization: Bearer`. Il conserve le jeton OAuth automatique pendant la session et le renouvelle avant échéance ou après un HTTP 401. Le statut HTTP distingue authentification, autorisation, requête invalide et quota.
- `meteo_ui.py` charge les identifiants depuis les variables d’environnement ou les secrets locaux et transmet le code de la station sélectionnée au test d’accès.
- `station_picker.py` ouvre la recherche par nom ou code au démarrage. La carte se charge à la demande. Elle transfère au navigateur une liste compacte de coordonnées et d’infobulles pour instancier les marqueurs en JavaScript. Les données de la carte et les libellés de sélection sont mis en cache.

## Références

- [Durée maximale d’une clé API Météo-France](https://confluence-meteofrance.atlassian.net/wiki/spaces/OpenDataMeteoFrance/pages/457803483/Quelle%2Best%2Bla%2Bdur%2Be%2Bmaximum%2Bpour%2Bun%2Btoken%2BAPI%2BKey)
- [Documentation de l’API Données climatologiques Météo-France](https://confluence-meteofrance.atlassian.net/wiki/spaces/OpenDataMeteoFrance/pages/854261785/API%2BCibl%2Be%2BClim%2BFR)
- [Fiche du poste d’Orly](https://donneespubliques.meteofrance.fr/metadonnees_publiques/fiches/fiche_91027002.pdf)
- [Documentation du fichier météo ApacheSim](https://help.iesve.com/ve2025/section__apachesim.htm)
- [Spécification EnergyPlus Weather (EPW)](https://energyplus.net/assets/nrel_custom/pdfs/pdfs_v9.6.0/AuxiliaryPrograms.pdf#page=63)
- [Modèle de décomposition solaire d’Erbs](https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.irradiance.erbs.html)
