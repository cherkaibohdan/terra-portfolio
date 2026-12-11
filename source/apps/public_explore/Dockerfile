# Build context is the repository root (see compose.yaml) so the lead finder
# package in src/cavemap/leads can be copied. The image mirrors the repo layout:
# /app/apps/public_explore and /app/src, which api.py and leads.py rely on.
FROM python:3.12-slim
WORKDIR /app/apps/public_explore
COPY apps/public_explore/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home terra && mkdir /data && chown terra:terra /data
COPY src/cavemap/__init__.py /app/src/cavemap/__init__.py
COPY src/cavemap/leads /app/src/cavemap/leads
COPY apps/public_explore/api.py apps/public_explore/account.py apps/public_explore/store.py apps/public_explore/server.py apps/public_explore/bootstrap.py apps/public_explore/marketing.py apps/public_explore/creative.py apps/public_explore/acquisition.py apps/public_explore/leads.py apps/public_explore/catalog.py apps/public_explore/raw_evidence.py apps/public_explore/observations.py apps/public_explore/import_source_circles.py apps/public_explore/seed.json ./
COPY apps/public_explore/static ./static
COPY apps/public_explore/raw_evidence_static ./raw_evidence_static
COPY apps/public_explore/observation_static ./observation_static
USER terra
ENV TERRA_DATA=/data
EXPOSE 8781
CMD ["python", "server.py", "--host", "0.0.0.0", "--port", "8781"]
