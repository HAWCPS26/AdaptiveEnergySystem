FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY tcl_heating_unit.py streamlit_app.py ./

EXPOSE 4841 8501