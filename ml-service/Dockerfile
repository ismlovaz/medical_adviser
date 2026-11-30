# Smart Medical Advisor - ML Microservice
FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Code, data and the tuned hyperparameters from notebooks/model_experiments.ipynb
COPY src/ ./src/
COPY demo/ ./demo/
COPY data/ ./data/
COPY reports/best_params.json ./reports/best_params.json

# Train the models inside the image so the pickled models always match the installed
# library versions (takes a few minutes on the first build, cached afterwards).
RUN python -m src.train_pipeline

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
