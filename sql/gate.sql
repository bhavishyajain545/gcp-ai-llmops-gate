-- database llmops, owned by role llmops (the gate creates its tables on start). Idempotent.
SELECT 'CREATE ROLE llmops LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'llmops') \gexec
ALTER ROLE llmops PASSWORD :'pw';
SELECT 'CREATE DATABASE llmops OWNER llmops' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'llmops') \gexec
