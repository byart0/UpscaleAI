FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY --chown=10001:10001 . /app/
RUN mkdir -p /app/media/uploads /app/media/outputs \
    && chown -R 10001:10001 /app/media \
    && chmod 0750 /app/media /app/media/uploads /app/media/outputs

EXPOSE 8000

USER 10001:10001

CMD ["gunicorn", "config.wsgi:application", "--bind=0.0.0.0:8000", "--workers=2", "--threads=2", "--timeout=120", "--access-logfile=-", "--error-logfile=-"]