# Pipeline & data model diagrams

## 1. End-to-end flow

```mermaid
flowchart LR
    EIA[("EIA website<br/>daily spot prices")]
    GEN["generate_sales.py<br/>synthetic sales"]

    subgraph AWS["AWS (us-east-1)"]
        EB(["EventBridge<br/>every day 15:00 UTC"])
        L["Lambda<br/>fetch_prices"]
        S3[("S3 bucket<br/>raw/ landing zone")]
    end

    subgraph SF["Snowflake / DuckDB"]
        RAW[raw] --> STG[staging] --> MART["marts<br/>star schema"]
    end

    AG{{"AI agent<br/>read-only run_sql"}}
    U(["Analyst"])

    EB -- "triggers" --> L
    EIA -- "downloads prices daily" --> L
    L -- "raw/prices/" --> S3
    GEN -- "one-time upload<br/>raw/sales/" --> S3
    S3 --> RAW
    MART --> AG
    U <--> AG
```

## 2. Star schema (marts layer)

One fact table in the center with four dimensions around it.
`mart_margin_monthly` is a summary derived from `fct_sales`, and it is the table the agent queries.

```mermaid
erDiagram
    fct_sales }o--|| dim_date     : "date_id"
    fct_sales }o--|| dim_product  : "product_id"
    fct_sales }o--|| dim_region   : "region_id"
    fct_sales }o--|| dim_customer : "customer_id"
    fct_sales ||--o{ mart_margin_monthly : "summarized into"

    fct_sales {
        bigint sale_id PK
        date date_id FK
        string product_id FK
        string region_id FK
        string customer_id FK
        int volume_gal
        double unit_price_usd_gal
        double unit_cost_usd_gal
        double revenue_usd
        double cost_usd
        double margin_usd
    }
    dim_date {
        date date_id PK
        int year
        int quarter
        string year_quarter
        string year_month
        boolean is_weekend
    }
    dim_product {
        string product_id PK
        string product_name
        double opex_usd_gal
    }
    dim_region {
        string region_id PK
    }
    dim_customer {
        string customer_id PK
        string segment
    }
    mart_margin_monthly {
        string year_month
        string year_quarter
        string product_id
        string region_id
        double margin_usd
        double margin_usd_per_gal
        double margin_pct
    }
```

## 3. Table flow by layer

From the source files to what the agent reads.

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        A1[("EIA<br/>spot prices")]
        A2[("Synthetic sales<br/>Parquet by date")]
        A3[("Customers<br/>CSV")]
    end

    subgraph RAW["raw (faithful copy)"]
        R1[raw.prices]
        R2[raw.sales]
        R3[raw.customers]
    end

    subgraph STG["staging (clean)"]
        S1[staging.crude_daily<br/>WTI every day]
        S2[staging.sales<br/>deduplicated]
        S3[staging.customers]
    end

    subgraph MART["marts (star schema)"]
        F[fct_sales]
        D1[dim_date]
        D2[dim_product]
        D3[dim_region]
        D4[dim_customer]
        M[mart_margin_monthly]
    end

    AG{{"Agent<br/>read-only run_sql"}}

    A1 --> R1 --> S1
    A2 --> R2 --> S2
    A3 --> R3 --> S3
    S1 --> F
    S2 --> F
    S1 --> D1
    S2 --> D3
    S3 --> D4
    D2 --> F
    F --> M
    M --> AG
```
