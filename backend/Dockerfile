FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY . .

EXPOSE 5000

CMD ["sh", "-c", "gunicorn wsgi:app --worker-class gthread --workers 1 --threads 8 --timeout 300 --bind 0.0.0.0:${PORT:-5000}"]
