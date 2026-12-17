# 1. Business Understanding

**Objectif métier.** Aider une équipe Data d'un acteur de la communication extérieure (démonstration inspirée de problématiques possibles chez JCDecaux — *aucune donnée ni infrastructure JCDecaux n'est utilisée*) à anticiper la fréquentation de sites urbains la semaine suivante, pour planifier des campagnes et des opérations.

**Objectif Data Science.** Prévoir, chaque jour et pour chaque site, la fréquentation quotidienne des 7 jours suivants (régression), avec une erreur (WAPE) inférieure aux méthodes naïves utilisées comme référence, et un intervalle d'incertitude défendable.

**Méthodologie.** Substitut mesurable et ouvert : comptages vélo de la Ville de Paris, enrichis de météo, calendrier, événements et géographie.

**Choix.** Horizon 7 jours (planification hebdomadaire) ; métrique WAPE (lisible en %, pondère les gros sites) ; MAE, RMSE et biais en complément.

**Limites (à dire clairement).** Les comptages vélo ≠ piétons ≠ audience publicitaire. Ils mesurent un flux de mobilité corrélé à l'activité d'un lieu, pas une exposition à un support.

**Livrables.** Plateforme Docker reproductible, API, dashboard, modèle suivi (MLflow), documentation CRISP-DM.
