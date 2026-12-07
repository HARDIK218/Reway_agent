FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
COPY reway_agent ./reway_agent
COPY tools ./tools
ENV REWAY_DB=/data/reway.db
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "reway_agent.app:app", "--host", "0.0.0.0", "--port", "8000"]
