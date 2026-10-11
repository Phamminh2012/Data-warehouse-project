-- POSTGRES_DB creates `airflow`; the other two live in the same instance.
CREATE DATABASE iceberg_catalog;
-- Marquez's bundled config hardcodes user/password marquez/marquez.
CREATE ROLE marquez LOGIN PASSWORD 'marquez';
CREATE DATABASE marquez OWNER marquez;
