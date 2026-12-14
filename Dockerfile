FROM node:22-bookworm-slim AS studio
WORKDIR /build
COPY studio-ui/package.json studio-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY studio-ui/ ./
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 daylight \
    && useradd --uid 10001 --gid daylight --no-create-home daylight \
    && install -d -m 0700 -o daylight -g daylight /var/lib/daylight \
    && install -m 0600 -o daylight -g daylight /dev/null /var/lib/daylight/.volume
COPY app app
COPY agent_mcp agent_mcp
COPY web web
COPY deploy deploy
COPY --from=studio /build/dist studio-ui/dist
USER daylight:daylight
EXPOSE 8765
CMD ["python", "-m", "deploy.selfhost", "serve"]
