FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Dependências do sistema (se precisar do curl/wget para healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl wget && rm -rf /var/lib/apt/lists/*

# Instale deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copie a aplicação
COPY . .

# Exponha a porta do FastAPI
EXPOSE 8081

# Start (uvicorn)
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8081"]
# Alternativa gunicorn:
# CMD ["gunicorn", "-w", "2", "-k", "uvicorn.workers.UvicornWorker", "-b", "0.0.0.0:8081", "main:app"]
