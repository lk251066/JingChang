FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS frontend
USER node
WORKDIR /home/node
COPY --chown=node:node web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY --chown=node:node web/index.html web/tsconfig.json ./
COPY --chown=node:node web/public/ ./public/
COPY --chown=node:node web/src/ ./src/
RUN --network=none npm run build

FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    JINGCHANG_CONTAINER=1 \
    JINGCHANG_PORT=8741 \
    JINGCHANG_DATA=/var/lib/jingchang \
    HOME=/var/lib/jingchang
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && ffprobe -version \
    && ffmpeg -hide_banner -encoders | grep -q ' libx264 ' \
    && install -d -m 0700 -o 10001 -g 10001 "$JINGCHANG_DATA"
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir --require-hashes -r requirements.txt \
    && python -m pip check
COPY launch.py director.py LICENSE THIRD_PARTY_NOTICES.md ./
COPY server/ ./server/
COPY --from=frontend /home/node/dist/ ./web/dist/

USER 10001:10001
EXPOSE 8741
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import json,sys,urllib.request as u; r=u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8741/api/health',timeout=3); sys.exit(json.load(r).get('service')!='jingchang')"]
CMD ["python", "-B", "-X", "utf8", "launch.py", "--serve", "--container"]
