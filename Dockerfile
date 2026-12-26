FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bmguangya.py .
COPY scripts scripts
COPY webui webui
ENV PYTHONDONTWRITEBYTECODE=1 BMGUANGYA_HOST=0.0.0.0 BMGUANGYA_DATA=/data \
    BMGUANGYA_ALIST=http://host.docker.internal:5244
VOLUME /data
EXPOSE 9988
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:9988/api/session', timeout=4)"]
CMD ["python", "bmguangya.py", "--no-browser"]
