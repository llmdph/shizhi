-- Only executed on the first initialization of the PostgreSQL volume.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE ALL ON DATABASE shizhi FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

CREATE ROLE shizhi_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE shizhi_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
DO $$
BEGIN
    EXECUTE format('ALTER ROLE shizhi_migrator PASSWORD %L',
                   btrim(pg_read_file('/run/secrets/pg_migrator'), E'\r\n'));
    EXECUTE format('ALTER ROLE shizhi_app PASSWORD %L',
                   btrim(pg_read_file('/run/secrets/pg_app'), E'\r\n'));
END $$;

GRANT CONNECT ON DATABASE shizhi TO shizhi_migrator, shizhi_app;
CREATE SCHEMA app AUTHORIZATION shizhi_migrator;
GRANT USAGE ON SCHEMA app TO shizhi_app;
ALTER ROLE shizhi_migrator IN DATABASE shizhi SET search_path = app, public;
ALTER ROLE shizhi_app IN DATABASE shizhi SET search_path = app, public;
ALTER DEFAULT PRIVILEGES FOR ROLE shizhi_migrator IN SCHEMA app
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO shizhi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE shizhi_migrator IN SCHEMA app
    GRANT USAGE, SELECT ON SEQUENCES TO shizhi_app;
COMMIT;
