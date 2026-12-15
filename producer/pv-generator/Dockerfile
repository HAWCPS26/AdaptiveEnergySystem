FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY profiles_50hertz.csv profiles.py pv_anlage.py main.py ./

ENV PV_HOST=0.0.0.0 \
    PV_PORT=4847 \
    PV_DISCOVERY_URL=opc.tcp://pv-generator:4847/AdaptiveEnergySystem/PVGenerator \
    LDS_URL=opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery \
    TICKGEN_URL=opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen \
    PV_PROFILE=summer \
    PV_FORECAST_STEPS=4

EXPOSE 4847

CMD ["python", "main.py"]
