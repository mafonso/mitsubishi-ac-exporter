FROM python:3.15-alpine

ENV PYTHONUNBUFFERED=1

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY mitsubishi_ac_exporter /app/mitsubishi_ac_exporter
WORKDIR /app

USER nobody
EXPOSE 8089/tcp
CMD ["python", "-m", "mitsubishi_ac_exporter", "/config/config.yaml"]
