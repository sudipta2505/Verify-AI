FROM node:20-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ .
RUN npm run build

FROM python:3.11-slim
# Tesseract reads the text in uploaded images (image checks).
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
USER user
ENV PATH="/home/user/.local/bin:$PATH" DATABASE_URL=sqlite:////home/user/verify.db COOKIE_SECURE=1
WORKDIR /home/user/app
COPY --chown=user backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
COPY --chown=user backend/ .
COPY --from=web --chown=user /web/dist ./static
# The local Wikipedia copy (~15 GB) is not baked into the image: build it on the server with
# `python build_wikipedia_dump.py` or copy it in, and mount it at this path.
ENV WIKIPEDIA_LOCAL_PATH=/data/wikipedia/enwiki.sqlite
EXPOSE 7860
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/health')"
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "7860", "--proxy-headers", "--forwarded-allow-ips", "*"]
