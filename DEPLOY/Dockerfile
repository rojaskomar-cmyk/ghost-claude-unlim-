FROM python:3.12-slim

WORKDIR /gateway

COPY pyproject.toml ./
COPY CONFIG ./CONFIG
COPY CONVERTER ./CONVERTER
COPY DASHBOARD ./DASHBOARD
COPY RUNTIME ./RUNTIME

RUN pip install --no-cache-dir .

EXPOSE 4000

ENTRYPOINT ["python", "main.py"]

