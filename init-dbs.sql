-- Runs once, when the PostgreSQL container starts with an empty data volume.
--
-- Database-per-service: three databases, each owned by its own login role.
-- PUBLIC loses the CONNECT privilege, so the credentials of one microservice
-- cannot even open another microservice's database. Services exchange data
-- only through their REST APIs. (Passwords are local-development defaults.)

CREATE ROLE account_svc     LOGIN PASSWORD 'account_pw';
CREATE ROLE transaction_svc LOGIN PASSWORD 'transaction_pw';
CREATE ROLE fraud_svc       LOGIN PASSWORD 'fraud_pw';

CREATE DATABASE account_db     OWNER account_svc;
CREATE DATABASE transaction_db OWNER transaction_svc;
CREATE DATABASE fraud_db       OWNER fraud_svc;

REVOKE ALL ON DATABASE account_db     FROM PUBLIC;
REVOKE ALL ON DATABASE transaction_db FROM PUBLIC;
REVOKE ALL ON DATABASE fraud_db       FROM PUBLIC;
