FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements.txt

RUN pip install --no-cache-dir -r requirements.txt \
    && pip install gunicorn

COPY . app

EXPOSE 8001

CMD ["gunicorn", "--bind", "0.0.0.0:8001", "spt_labeler_web.wsgi:application"]

