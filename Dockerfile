# Railway builds and runs this. DejaVu fonts are installed because the
# timeline image needs a font with Cyrillic; without it the labels fall
# back to Pillow's tiny built-in font.
FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY littlebot.py .
COPY relay ./relay

# Unbuffered so print() lines show up in Railway's log view right away
ENV PYTHONUNBUFFERED=1
CMD ["python", "littlebot.py"]
