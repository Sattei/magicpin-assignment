FROM python:3.11-slim
WORKDIR /srv/vera
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN mkdir -p /srv/vera/data
ENV PORT=8080 DATABASE_PATH=/srv/vera/data/vera.db
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
