FROM python:3.12-slim

WORKDIR /app

# Dependencies first: they change rarely, so this layer stays cached
# when only the code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the embedding model into the image, so the API and the daily ingest job
# start without downloading it. This layer sits before COPY src/ so code changes
# reuse it. The code reads both variables (src/config.py), so the model loaded
# at run time is the one downloaded here.
ENV EMBEDDING_MODEL=BAAI/bge-small-en-v1.5 \
    EMBEDDING_CACHE_DIR=/app/models
RUN python -c "import os; from fastembed import TextEmbedding; \
TextEmbedding(model_name=os.environ['EMBEDDING_MODEL'], cache_dir=os.environ['EMBEDDING_CACHE_DIR'])"

COPY src/ ./src/

# Documentation only; the real port mapping is `docker run -p`.
EXPOSE 8000

# 0.0.0.0, not the default 127.0.0.1, so traffic from outside the container gets in.
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
