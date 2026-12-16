FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=5002

WORKDIR /app

RUN addgroup --system sitex && adduser --system --ingroup sitex sitex

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/data /app/exports && chown -R sitex:sitex /app/data /app/exports
USER sitex

EXPOSE 5002

CMD ["sh", "-c", "gunicorn app:app --bind 0.0.0.0:${PORT:-5002} --workers 2 --threads 4"]
