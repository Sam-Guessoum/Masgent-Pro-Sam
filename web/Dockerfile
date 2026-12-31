FROM node:22-slim AS frontend
WORKDIR /frontend
COPY web/package*.json ./
RUN npm ci
COPY web/index.html ./
COPY web/public ./public
COPY web/vite.config.js ./
COPY web/src ./src
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 MPLBACKEND=Agg MASGENT_WEB_DATA=/data OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
ARG INSTALL_CHGNET=1
WORKDIR /app
COPY web/requirements*.txt ./web/
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r web/requirements.txt \
    && if [ "$INSTALL_CHGNET" = "1" ]; then \
         pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
         && pip install --no-cache-dir -r web/requirements-mlp.txt; \
       fi \
    && useradd --create-home --uid 10001 masgent \
    && mkdir /data && chown masgent:masgent /data
COPY pyproject.toml ./
COPY src ./src
COPY streamlit_app/core ./streamlit_app/core
COPY streamlit_app/assets/structures ./streamlit_app/assets/structures
COPY streamlit_app/assets/neb ./streamlit_app/assets/neb
COPY streamlit_app/assets/ml ./streamlit_app/assets/ml
# Q_Infinite is not copied in: the server downloads it from its private repository at run time
# (set MASGENT_Q_INFINITE_TOKEN; see web/README.md).
COPY streamlit_app/assets/examples/dos_band_Si ./streamlit_app/assets/examples/dos_band_Si
COPY web/ai_keys.py web/server.py web/catalog_merge.py web/cluster.py web/cluster_neb.py web/cluster_env.py web/cluster_queue.py web/q_infinite.py ./web/
COPY --from=frontend /frontend/dist ./web/dist
USER masgent
EXPOSE 8080
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "web.server:create_app()"]
