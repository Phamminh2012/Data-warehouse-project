## Infrastructure

Use docker to deploy in any enviroment:
- postgres: storing metadata file
- rustfs: s3 compatible object, it holds the bronze raws and iceberg data file
- Trino: distributed sql engine
- Airflow: orchestration
- marquez + marquez-web: openLineage for data tracking
- Streamlit: final dashboard