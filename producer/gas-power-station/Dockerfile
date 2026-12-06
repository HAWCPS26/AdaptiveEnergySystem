FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py config.py tick_client.py ./
COPY components/ ./components/

EXPOSE 4843

CMD ["python", "main.py"]
