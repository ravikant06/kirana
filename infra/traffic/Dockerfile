# Traffic generator image (K4). Standard library only: no pip install.
#   docker build -t kirana-traffic:dev infra/traffic/
FROM python:3.12-slim
WORKDIR /app
COPY traffic.py .
RUN useradd --system --uid 10001 traffic
USER traffic
ENV PYTHONUNBUFFERED=1
CMD ["python", "traffic.py"]
