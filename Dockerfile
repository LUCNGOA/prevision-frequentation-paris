# Image unique de l'application (worker, API, dashboard, serveur Prefect, serveur MLflow) :
# une seule construction, une seule couche de dépendances partagée → économie de disque et de RAM de build.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    MPLBACKEND=Agg

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl tini \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements/base.lock requirements/dev.lock requirements/
RUN pip install --root-user-action=ignore -r requirements/dev.lock

RUN useradd --create-home --uid 1000 udip
COPY --chown=udip:udip . /app
RUN chmod +x /app/legacy/reproduce.sh \
 && mkdir -p /tmp/udip-models /tmp/udip-cache && chown -R udip:udip /tmp/udip-models /tmp/udip-cache

USER udip
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "udip.cli", "status"]
