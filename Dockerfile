FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBUG=False

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN SECRET_KEY=only-for-this-build python manage.py collectstatic --noinput \
    && useradd --uid 1000 --no-create-home app \
    && mkdir /data && chown app /data

# The database goes in /data, so a volume mounted there keeps it between restarts.
ENV DATABASE_PATH=/data/db.sqlite3
USER 1000

EXPOSE 8000
CMD ["gunicorn", "glitchgetaway.wsgi", "--bind", "0.0.0.0:8000", "--workers", "2", "--worker-tmp-dir", "/dev/shm"]
