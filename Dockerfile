FROM python:3.12-slim

# Install libmagic system dependency
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic1 \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements.txt

RUN pip install --no-cache-dir -r requirements.txt \
    && pip install gunicorn

COPY . /app

EXPOSE 8001

CMD ["gunicorn", "--bind", "0.0.0.0:8001", "spt_labeler_web.wsgi:application"]

