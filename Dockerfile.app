# The FinSight app: cost and capacity linked. The root Dockerfile is the public sample site.
FROM node:22-alpine AS frontend
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY requirements-app.txt ./
RUN pip install --no-cache-dir -r requirements-app.txt
COPY src ./src
COPY --from=frontend /app/dist ./frontend/dist
RUN useradd --uid 1000 --create-home finsight && mkdir /data && chown finsight /data
USER finsight
ENV DATABASE_PATH=/data/finsight.db PYTHONPATH=/app/src PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8100
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8100/health', timeout=3)"
CMD ["uvicorn", "finsight.fleet.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8100"]
