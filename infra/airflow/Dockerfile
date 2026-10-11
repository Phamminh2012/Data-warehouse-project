FROM apache/airflow:3.3.2-python3.12
# Pin airflow itself so pip never upgrades/downgrades it while resolving providers.
RUN pip install --no-cache-dir \
    "apache-airflow==3.3.2" \
    "apache-airflow-providers-trino" \
    "apache-airflow-providers-openlineage" \
    "pyiceberg[pyarrow,sql-postgres]==0.12.0" \
    pandas requests trino pytest
