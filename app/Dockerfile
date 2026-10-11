FROM python:3.12-slim
RUN pip install --no-cache-dir streamlit plotly pandas trino
WORKDIR /app
CMD ["streamlit", "run", "Home.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.runOnSave=true"]
