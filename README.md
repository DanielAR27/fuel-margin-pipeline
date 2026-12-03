<div align="center">

# Fuel Margin Pipeline

**An end-to-end data pipeline on AWS and Snowflake that analyzes fuel sales margins,<br>with an AI agent that answers business questions in plain language.**

<img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
<img src="https://img.shields.io/badge/SQL-336791?style=for-the-badge&logo=postgresql&logoColor=white" alt="SQL">
<img src="https://img.shields.io/badge/DuckDB-FFF000?style=for-the-badge&logo=duckdb&logoColor=black" alt="DuckDB">
<img src="https://img.shields.io/badge/Snowflake-29B5E8?style=for-the-badge&logo=snowflake&logoColor=white" alt="Snowflake">
<br>
<img src="https://img.shields.io/badge/AWS_Lambda-FF9900?style=for-the-badge&logo=awslambda&logoColor=white" alt="AWS Lambda">
<img src="https://img.shields.io/badge/Amazon_S3-569A31?style=for-the-badge&logo=amazons3&logoColor=white" alt="Amazon S3">
<img src="https://img.shields.io/badge/Apache_Parquet-50ABF1?style=for-the-badge&logo=apacheparquet&logoColor=white" alt="Apache Parquet">
<img src="https://img.shields.io/badge/Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini">

<br><br>

<img src="docs/img/architecture.jpg" alt="Fuel Margin Pipeline architecture: EIA prices and synthetic sales land in S3, flow through Snowflake layers, and are queried by a read-only AI agent" width="900">

<br><br>

| **~2.5 M** | **8** | **37 s** | **0.12** | **< $0.10** |
|:---:|:---:|:---:|:---:|:---:|
| synthetic sales rows | real EIA price series | full Snowflake build | Snowflake credits used<br>(build + demo + agent) | monthly AWS cost (est.) |

</div>

Real EIA spot prices land in S3 every day through a scheduled Lambda. Synthetic sales are loaded into Snowflake and modeled in SQL layers (raw → staging → marts) as a star schema. A tool-calling agent with **read-only** access to the marts answers questions such as *"Which product had the worst margin last quarter?"*

> [!NOTE]
> Spot and crude prices are **real** (U.S. Energy Information Administration). Sales and customers are **synthetic**, generated with Python and anchored to the real daily prices. They do not represent any real company.

**Contents:**
[How it works](#how-it-works) ·
[The agent](#the-agent) ·
[Data and model](#data-and-model) ·
[Snowflake features](#snowflake-features) ·
[Cost](#cost) ·
[Design decisions](#design-decisions) ·
[Run it](#run-it) ·
[Repository](#repository) ·
[Possible extensions](#possible-extensions)

---

## How it works

| Step | Where | What happens |
|---|---|---|
| **1. Ingest prices** | AWS Lambda + EventBridge | Every day at 15:00 UTC, a Lambda downloads the last 30 days of EIA spot prices and writes a CSV to S3. |
| **2. Land sales** | Python + S3 | ~2.5 M synthetic sales are generated once and uploaded as Parquet, partitioned by date. |
| **3. Load** | Snowflake | `COPY INTO` reads the bucket through a storage integration into the `RAW` schema. |
| **4. Transform** | Snowflake SQL | `STAGING` cleans the data; `MARTS` holds a star schema and a monthly summary. |
| **5. Ask** | Gemini + Snowflake | The agent turns a question into SQL, runs it with a read-only role, and answers with the numbers. |

Detailed flow, star schema, and table lineage diagrams: [docs/diagrams.md](docs/diagrams.md).

---

## The agent

<img src="docs/img/agent.png" alt="The agent answering 'Which product had the worst margin last quarter?': it runs three read-only SQL queries and answers that gasoline had the lowest margin" width="900">

- **Grounded answers.** Every number comes from a query the agent ran, and every query is printed on screen.
- **Two modes.** Runs against Snowflake with a read-only role. A `--local` flag swaps in a DuckDB copy of the marts, so anyone can try it without a cloud account or credits.
- **English or Spanish.** Answers come back in the language you ask in. See [Run it](#run-it) to try it.

### Why it cannot break anything

The security boundary is the **database role, not the prompt**. Even if the model wrote a destructive query, Snowflake would refuse it.

| Layer | Protection |
|---|---|
| **Snowflake role** | `AGENT_READONLY` has `SELECT` on the `MARTS` schema and nothing else. `RAW`, `STAGING`, and the S3 stage are invisible; `DELETE`, `CREATE`, and `DROP` are rejected. |
| **Snowflake user** | `AGENT_SVC` signs in with a key pair (no password) and has a 30 s statement timeout. |
| **Local mode** | With `--local`, the DuckDB file holds only the marts and is opened read-only, with external access disabled and the configuration locked. |
| **Tool code** | Accepts exactly one `SELECT`/`WITH` statement per call and returns at most 200 rows. |
| **Audit** | Every agent query carries `QUERY_TAG = 'fuel-margin-agent'` for review in Snowflake's query history. |

Tested by trying to `DELETE`, sending two statements at once, hiding a `DELETE` inside a `WITH`, and reading `RAW`, `STAGING`, and the stage files. All were blocked.

---

## Data and model

| Dataset | Source | Rows* | Grain |
|---|---|---|---|
| **Spot prices** | EIA, 8 daily series (official XLS files, from 2023-01-03) | ~7,800 | day × series |
| **Sales** | Synthetic (`src/generate_sales.py`, seed 42) | ~2.5 M | one sale |
| **Customers** | Synthetic | 600 | one customer |

<sub>*Counts grow slightly as new EIA trading days are published.</sub>

**EIA series:** WTI and Brent crude (converted from USD/barrel to USD/gallon ÷ 42); jet fuel (Gulf Coast); ULSD diesel (Gulf Coast, New York Harbor, Los Angeles); conventional gasoline (Gulf Coast, New York Harbor).

**Margin:** `margin = revenue − cost`, where `cost per gallon = WTI crude on the sale date + operating cost per product`. Operating costs (jet fuel $0.35, diesel $0.30, gasoline $0.30 per gallon) are **assumptions** stored in `dim_product`.

<details>
<summary><b>How the synthetic sales are built</b></summary>

- **Price:** `unit price = real spot price of the day + customer-segment markup + per-customer markup + noise`, so margins move with the real market.
- **Coverage & seasonality:** sales exist only for product/region pairs with a real spot price, with monthly volume seasonality per product.
- **Customers:** four segments (airline, trucking fleet, retail station, wholesale distributor).
- **Intentional dirt:** 0.05% duplicated rows and 0.05% missing customers, so staging has real cleaning to do.
- **Storage:** Parquet partitioned by date (`sale_date=YYYY-MM-DD/`, ~55 MB).

</details>

### SQL layers

| Layer | Purpose | Tables |
|---|---|---|
| **RAW** | Faithful copy of files plus `_source_file` and `_loaded_at` | `sales`, `prices`, `customers` |
| **STAGING** | Deduplicated and typed; missing customers flagged `UNKNOWN`; WTI forward-filled over weekends; latest value kept per `(price_date, series)` | `sales`, `prices`, `customers`, `crude_daily` |
| **MARTS** | Star schema (`fct_sales` + `dim_date`, `dim_product`, `dim_region`, `dim_customer`) + monthly aggregate (`mart_margin_monthly`, the agent's main table) | 6 tables (see [docs/diagrams.md](docs/diagrams.md)) |

The same SQL layers also run locally on DuckDB ([sql/](sql/)). Results match Snowflake to the cent.

---

## Snowflake features

[snowflake/04_demo_time_travel_clone.sql](snowflake/04_demo_time_travel_clone.sql) breaks things on purpose and repairs them (`python src/demo_snowflake.py`).

| Feature | What the demo does | Result |
|---|---|---|
| **Time Travel** | Deletes every diesel sale "by mistake", then restores them using `BEFORE (STATEMENT => <query id>)` | 1,193,028 rows back in < 1 s, no backup |
| **UNDROP** | Drops `MART_MARGIN_MONTHLY` and brings it back | Data and grants restored; the agent can still read it |
| **Zero-copy clone** | Clones the `MARTS` schema (~2.5 M rows) and modifies diesel opex in the clone | Ready in 6.7 s; production untouched |

A clone copies metadata, not data: it uses no extra storage until it diverges, and creation time scales with object count rather than row count.

<details>
<summary><b>Actual demo output</b></summary>

```text
[ 0.2s] step=1. before                            | total_rows=2539124 | diesel_rows=1193028
[ 0.4s]    DELETE FROM FCT_SALES WHERE product_id = 'diesel'          <- the "oops"
[ 0.2s] step=2. after the bad DELETE              | total_rows=1346096 | diesel_rows=0
[ 0.2s] step=3. time travel: BEFORE the DELETE    | total_rows=2539124 | diesel_rows=1193028
[ 0.9s]    INSERT INTO FCT_SALES SELECT * FROM FCT_SALES BEFORE (STATEMENT => oops) ...
[ 0.3s] step=4. restored                          | total_rows=2539124 | diesel_rows=1193028
[ 0.3s]    DROP TABLE MART_MARGIN_MONTHLY
[ 0.2s]    UNDROP TABLE MART_MARGIN_MONTHLY
[ 0.2s] step=6. after UNDROP                      | total_rows=288
[ 6.7s]    CREATE SCHEMA MARTS_DEV CLONE MARTS                      <- 2.5 M rows, no data copied
[ 0.4s] step=7. clone created                     | prod_rows=2539124 | dev_rows=2539124
[ 0.6s]    UPDATE MARTS_DEV.DIM_PRODUCT SET opex_usd_gal = 0.50 WHERE product_id = 'diesel'
[ 0.3s] step=8. clone changed, prod untouched     | prod_diesel_opex=0.30 | dev_diesel_opex=0.50
[ 0.3s]    DROP SCHEMA MARTS_DEV
```

</details>

---

## Cost

| Service | Usage | Cost |
|---|---|---|
| **Snowflake** (measured) | Full build (~2.5 M rows) + demo + agent questions | **0.12 credits** (~$0.36*) |
| **Snowflake** (measured) | One agent question (60 s minimum billing) / repeat within 24 h (cache) | ~0.017 credits (~$0.05*) / **$0** |
| **AWS** (estimated) | S3 (~55 MB), daily Lambda (~6 s), EventBridge, CloudWatch logs (14-day retention) | **< $0.10 / month** (within AWS always-free limits) |
| **Gemini API** | Agent queries (`gemini-flash-lite-latest`) | **$0** (free tier) |

<sub>*Approximate, at ~$3/credit on Enterprise edition. On a Snowflake trial this comes out of free credits, not out of pocket.</sub>

**Cost guardrails:**
- **XS warehouse with 60 s auto-suspend** and a **10-credit/month resource monitor** that suspends compute automatically.
- **No scheduled Snowflake tasks**; compute only runs when queried, and the agent reads a ~288-row summary table instead of 2.5 M rows.
- **One-command AWS teardown** (`bash infra/teardown_aws.sh`). In AWS, setting a free-tier AWS Budget alert is also recommended.

---

## Design decisions

<details>
<summary><b>Ingestion (AWS)</b></summary>

| Decision | Why |
|---|---|
| Lambda + EventBridge over Airflow/EC2 | A one-step daily job does not need an orchestrator; Lambda bills only for ~6 s/day. |
| Least-privilege Lambda IAM role | Only `s3:PutObject` under `raw/prices/` — cannot read, delete, or touch sales. |
| Overlapping 30-day window | Recovers missed days automatically and picks up EIA revisions; staging keeps the latest value. |
| Loud partial failures | If one series fails, the rest still land, but CloudWatch marks the run as failed. |
| 97 KB deployment package | Bundles only `xlrd` + stdlib instead of pandas (~50 MB) for fast cold starts. |
| Idempotent loads | `upload_to_s3.py` skips unchanged files; `COPY INTO` skips already-loaded files. |

</details>

<details>
<summary><b>Snowflake and security</b></summary>

| Decision | Why |
|---|---|
| Storage integration, not AWS access keys | Snowflake never stores AWS credentials; it assumes a read-only IAM role scoped to `raw/`. |
| External ID on IAM trust policy | Only this Snowflake account can assume the role (prevents the confused deputy problem). |
| Key-pair service users + RBAC split | No passwords, private keys outside the repo; `PIPELINE_ROLE` builds while `AGENT_READONLY` only reads `MARTS`. |
| Same region (`us-east-1`) | S3 and Snowflake share a region, avoiding cross-region egress charges. |

</details>

<details>
<summary><b>Modeling and agent</b></summary>

| Decision | Why |
|---|---|
| Weighted margins | Always `SUM(margin) / SUM(volume)` — never averaged percentages. |
| Pre-aggregated monthly mart | Answers most questions from ~288 rows: faster, cheaper, and less error-prone for an LLM. |
| Explicit quarter completeness | The system prompt tells the agent whether the latest quarter is complete instead of making it guess. |

</details>

---

## Run it

**Prerequisites:**
- **Local only:** **Python 3.10+** and a free **Gemini API key** from [aistudio.google.com](https://aistudio.google.com).
- **Cloud steps (optional):** **Git Bash** (on Windows), **AWS CLI v2** configured for `us-east-1` (with S3, IAM, Lambda, EventBridge, and CloudWatch Logs permissions), and a **Snowflake trial account** on **AWS, US East (N. Virginia)**.

```bash
python -m venv .venv && source .venv/Scripts/activate   # Git Bash on Windows; .venv/bin/activate on macOS/Linux
pip install -r requirements.txt
cp .env.example .env                                    # add GEMINI_API_KEY now; cloud vars come in steps 2–3
```

<details open>
<summary><b>1. Quick try: local warehouse and agent on DuckDB (no cloud needed)</b></summary>

```bash
python src/fetch_eia.py              # real EIA prices -> data/eia_prices.csv
python src/generate_sales.py         # synthetic sales -> data/sales/ (~20 s)
python src/build_warehouse.py        # DuckDB: raw -> staging -> marts
python src/agent/agent.py --local    # interactive agent (type 1–5, any question, '?' for help, 'q' to quit)
```

You can also ask a single question and exit:

```bash
python src/agent/agent.py --local "Which region had the best margin in 2025?"
```

</details>

<details>
<summary><b>2. AWS</b></summary>

In `.env`, uncomment `S3_BUCKET` and set it to `fuel-margin-<your-aws-account-id>`.

```bash
python src/upload_to_s3.py           # creates the S3 bucket if missing, then uploads sales, customers & prices
bash infra/deploy_lambda.sh          # IAM role + Lambda + daily EventBridge schedule
```

</details>

<details>
<summary><b>3. Snowflake</b></summary>

```bash
python src/generate_snowflake_keys.py   # key pairs in ~/.snowflake/keys + build/00_setup_account_FILLED.sql
```

Paste `build/00_setup_account_FILLED.sql` into a Snowsight worksheet and **Run All** as `ACCOUNTADMIN`. Then uncomment and fill `SNOWFLAKE_ACCOUNT` (printed as `account_identifier` by the last query in Snowsight) and the two key paths printed by the script in `.env`.

```bash
python src/snowflake_conn.py         # check: both service users connect
python src/setup_snowflake_s3.py     # IAM read role + storage integration + external stage
python src/build_snowflake.py        # COPY INTO raw -> staging -> marts (~40 s)
python src/demo_snowflake.py         # Time Travel + UNDROP + clone demo (restores what it breaks)
```

**Ask Snowflake.** With `SNOWFLAKE_ACCOUNT` set in `.env`, the agent queries the Snowflake marts as `AGENT_SVC` with the read-only `AGENT_READONLY` role:

```bash
python src/agent/agent.py                                              # interactive
python src/agent/agent.py "Which product had the worst margin last quarter?"   # single question
```

The header shows which warehouse it is connected to. If `SNOWFLAKE_ACCOUNT` is missing, or you pass `--local`, it uses the DuckDB copy instead.

`snowflake/00_setup_account.sql` creates the XS warehouse (`FUEL_MARGIN_WH`, 60 s auto-suspend, 10-credit resource monitor), the `FUEL_MARGIN` database (`RAW`, `STAGING`, `MARTS`), two roles (`PIPELINE_ROLE`, `AGENT_READONLY`), and two key-pair service users (`PIPELINE_SVC`, `AGENT_SVC`).

</details>

<details>
<summary><b>4. Clean up</b></summary>

```bash
bash infra/teardown_aws.sh           # removes schedule, Lambda, logs, both IAM roles, and asks before deleting the bucket
```

A Snowflake trial without a payment method expires automatically after 30 days.

</details>

---

## Repository

<details>
<summary><b>Folder layout</b></summary>

```text
├── src/
│   ├── fetch_eia.py                # download EIA prices (local)
│   ├── generate_sales.py           # synthetic sales generator
│   ├── build_warehouse.py          # SQL layers on DuckDB
│   ├── upload_to_s3.py             # create bucket if needed + upload local files to S3
│   ├── generate_snowflake_keys.py  # key pairs + filled setup SQL
│   ├── snowflake_conn.py           # key-pair connections (pipeline / agent)
│   ├── setup_snowflake_s3.py       # storage integration + external stage
│   ├── build_snowflake.py          # SQL layers on Snowflake
│   ├── demo_snowflake.py           # Time Travel + clone demo
│   └── agent/
│       ├── agent.py                # Gemini agent + terminal UI
│       └── sql_tool.py             # read-only run_sql (Snowflake / DuckDB)
├── sql/                            # DuckDB: 01_raw, 02_staging, 03_marts
├── snowflake/                      # Snowflake: 00_setup … 04_demo
├── lambda/fetch_prices/            # daily EIA price fetcher (AWS Lambda)
├── infra/                          # deploy and teardown scripts
└── docs/                           # diagrams and images
```

</details>

---

## Possible extensions

- **Continuous ingestion:** a second Lambda generating daily synthetic sales, loaded automatically with **Snowpipe** instead of batch `COPY INTO`.
- **dbt:** move the SQL layers to dbt for lineage, documentation, and data-quality tests.
- **Failure alerts:** a CloudWatch alarm + SNS email when the daily Lambda fails.
- **Web UI:** a small Streamlit chat in front of the same agent.

---

<sub>Spot price data: U.S. Energy Information Administration (eia.gov), public domain. Sales and customer data in this repository are synthetic.</sub>
