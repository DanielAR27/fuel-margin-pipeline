-- =====================================================================
-- 00_setup_account.sql  -  run ONCE as ACCOUNTADMIN in a Snowsight worksheet
-- Creates: cost guardrails, warehouse, database + schemas, RBAC roles,
--          and two key-pair service users (no passwords).
-- Replace the two <..._PUBLIC_KEY> placeholders before running
-- (contents of the .pub files, without the BEGIN/END lines).
-- =====================================================================
USE ROLE ACCOUNTADMIN;

-- ---------- 1. Cost guardrails ----------
-- Hard cap: the warehouse is suspended after 10 credits in a month.
CREATE RESOURCE MONITOR IF NOT EXISTS fuel_margin_monitor
  WITH CREDIT_QUOTA = 10 FREQUENCY = MONTHLY START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 50 PERCENT DO NOTIFY
           ON 90 PERCENT DO SUSPEND
           ON 100 PERCENT DO SUSPEND_IMMEDIATE;

-- Smallest size; pauses itself after 60 s idle, so it only bills while querying.
CREATE WAREHOUSE IF NOT EXISTS fuel_margin_wh
  WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE RESOURCE_MONITOR = fuel_margin_monitor;

-- The trial's default warehouse: make it pause quickly too.
ALTER WAREHOUSE IF EXISTS COMPUTE_WH SET AUTO_SUSPEND = 60;

-- ---------- 2. Database and layers ----------
CREATE DATABASE IF NOT EXISTS fuel_margin;
CREATE SCHEMA IF NOT EXISTS fuel_margin.raw;
CREATE SCHEMA IF NOT EXISTS fuel_margin.staging;
CREATE SCHEMA IF NOT EXISTS fuel_margin.marts;

-- ---------- 3. Roles (RBAC) ----------
-- pipeline_role builds and owns everything; agent_readonly can only read marts.
CREATE ROLE IF NOT EXISTS pipeline_role;
CREATE ROLE IF NOT EXISTS agent_readonly;
GRANT ROLE pipeline_role  TO ROLE SYSADMIN;   -- keep the standard role hierarchy
GRANT ROLE agent_readonly TO ROLE SYSADMIN;

GRANT USAGE ON WAREHOUSE fuel_margin_wh TO ROLE pipeline_role;
GRANT USAGE ON WAREHOUSE fuel_margin_wh TO ROLE agent_readonly;

GRANT OWNERSHIP ON DATABASE fuel_margin TO ROLE pipeline_role COPY CURRENT GRANTS;
GRANT OWNERSHIP ON ALL SCHEMAS IN DATABASE fuel_margin TO ROLE pipeline_role COPY CURRENT GRANTS;
GRANT CREATE INTEGRATION ON ACCOUNT TO ROLE pipeline_role;   -- for the S3 storage integration

-- Agent: SELECT on marts only. Future grants cover tables created later.
GRANT USAGE ON DATABASE fuel_margin TO ROLE agent_readonly;
GRANT USAGE ON SCHEMA fuel_margin.marts TO ROLE agent_readonly;
GRANT SELECT ON ALL TABLES    IN SCHEMA fuel_margin.marts TO ROLE agent_readonly;
GRANT SELECT ON FUTURE TABLES IN SCHEMA fuel_margin.marts TO ROLE agent_readonly;
GRANT SELECT ON FUTURE VIEWS  IN SCHEMA fuel_margin.marts TO ROLE agent_readonly;

-- ---------- 4. Service users: key-pair auth, cannot log in with a password ----------
CREATE USER IF NOT EXISTS pipeline_svc
  TYPE = SERVICE DEFAULT_ROLE = pipeline_role DEFAULT_WAREHOUSE = fuel_margin_wh
  RSA_PUBLIC_KEY = '<PIPELINE_SVC_PUBLIC_KEY>';
GRANT ROLE pipeline_role TO USER pipeline_svc;

CREATE USER IF NOT EXISTS agent_svc
  TYPE = SERVICE DEFAULT_ROLE = agent_readonly DEFAULT_WAREHOUSE = fuel_margin_wh
  RSA_PUBLIC_KEY = '<AGENT_SVC_PUBLIC_KEY>'
  STATEMENT_TIMEOUT_IN_SECONDS = 30;   -- runaway agent queries are cancelled
GRANT ROLE agent_readonly TO USER agent_svc;

-- Let you (the human) browse everything in Snowsight with both roles.
SET me = CURRENT_USER();
GRANT ROLE pipeline_role  TO USER IDENTIFIER($me);
GRANT ROLE agent_readonly TO USER IDENTIFIER($me);

-- ---------- 5. Account identifier (copy this value for the scripts) ----------
SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME() AS account_identifier;
