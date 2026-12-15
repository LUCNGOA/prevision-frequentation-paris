# Entretien JCDecaux – mercredi 16 déc, 14h00 (Teams)

## Pitch de 2 minutes (à dire avec tes mots)
1. **Le problème.** « Une régie d'affichage doit savoir combien de personnes passent devant chaque panneau, la semaine prochaine, pour vendre et planifier ses campagnes. »
2. **Ce que j'ai fait.** « J'ai pris les données ouvertes de comptage de Paris : 79 sites, 13 mois, passages par jour. Les compteurs vélo sont un substitut : je n'ai pas vos données d'audience. »
3. **Comment.** « J'ai d'abord posé des références simples, comme "même jour la semaine dernière" (17,7 % d'erreur). Puis un modèle de gradient boosting avec le calendrier et les jours fériés. »
4. **Résultat.** « 15,9 % d'erreur contre 17,5 % pour la meilleure référence. Le gain est surtout sur les jours fériés (55 % → 28 %) et les week-ends. »
5. **Au-delà.** « J'ai regroupé les sites en 3 profils (semaine, mixte, week-end) et mis en place un suivi de dérive avec réentraînement mensuel. »
6. **Honnêteté.** « Limites : 13 mois seulement, pas de météo. Avec vos données et 2 ans d'historique, je corrigerais les biais saisonniers. »

## 5 questions probables
**1. Pourquoi ce modèle et pas un plus simple ?**
J'ai comparé : le modèle bat la référence sur 58 sites sur 79, surtout les jours fériés. Un gain de 1,6 point sur 17,5 est modeste en semaine : je le dis tel quel.

**2. Comment as-tu évité de tricher (fuite de données) ?**
Variables connues au moins 7 jours avant la date prédite. Test sur les 60 derniers jours, jamais vus à l'entraînement.

**3. Quelle métrique et pourquoi ?**
WAPE : somme des erreurs ÷ somme des passages. Lisible en %, et les gros sites pèsent plus que les petits.

**4. Que se passe-t-il quand le modèle dérive ?**
Je réentraîne chaque mois et je suis l'erreur sur 14 jours. L'alerte se déclenche au-dessus de 1,5 × l'erreur normale. Avec 13 mois elle est trop sensible (changements de saison) : je la recalerais avec plus d'historique.

**5. Que ferais-tu avec plus de temps ?**
Météo, 2+ ans d'historique, événements (grèves, salons), vérification des pannes de capteurs, intervalles de confiance pour décider quand agir.

## Pièges à éviter
- Ne pas dire que les vélos = l'audience JCDecaux : c'est un **substitut**.
- Ne pas cacher les biais d'août/septembre : les nommer montre ta rigueur.
- Pas de question sur ton titre de séjour / salaire : si ça arrive, tu réponds calmement et tu me le dis après.

## À poser à la fin
- « Sur quelles données travaille l'équipe : audience, trafic, ventes ? »
- « À quoi ressemblerait une première mission en janvier ? »
- « Quelle est la durée et la date de début du stage ? »
