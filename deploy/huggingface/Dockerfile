# Hugging Face Space for MANTHAN. This file (and README.md next to it) go in the Space; the app code is
# pulled from GitHub at build time, so the Space never needs the code pushed to it.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

# Spaces run the container as user 1000
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    HF_HOME=/home/user/.cache/huggingface \
    PYTHONUNBUFFERED=1
WORKDIR /home/user

# Heavy, rarely-changing layers first so rebuilds are fast: CPU-only PyTorch and the embedding model
RUN pip install --no-cache-dir --user torch --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir --user "sentence-transformers>=3.0" && \
    python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5')"

# This file changes whenever GitHub main gets a new commit, so the clone below re-runs on every rebuild after a push
ADD https://api.github.com/repos/ved1704-stack/ai-interview-coach/git/refs/heads/main /tmp/github-main.json
RUN git clone --depth 1 https://github.com/ved1704-stack/ai-interview-coach.git app
WORKDIR /home/user/app
RUN pip install --no-cache-dir --user -r requirements-deploy.txt

# The model is already downloaded; don't let the server wait on the network for it
ENV HF_HUB_OFFLINE=1
EXPOSE 7860
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
