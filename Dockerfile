FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shopbot shopbot
RUN useradd --uid 1000 shop && mkdir /data && chown shop /data
USER shop
ENV DB_PATH=/data/shop.db PYTHONUNBUFFERED=1
VOLUME /data
CMD ["python", "-m", "shopbot"]
