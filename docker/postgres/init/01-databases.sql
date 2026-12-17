-- Exécuté une seule fois, à la création du volume : bases annexes de Prefect et MLflow.
-- (udip.cli.ensure_databases les recrée si le volume préexistait sans elles.)
CREATE DATABASE prefect;
CREATE DATABASE mlflow;
