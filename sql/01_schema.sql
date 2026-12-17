/* Star schema for Azure SQL Database. Safe to run again: it only creates what is missing.
   Money is stored in whole francs as decimal(14,2); calculated costs keep their cents. */
IF SCHEMA_ID('gold') IS NULL EXEC ('CREATE SCHEMA gold');
GO
IF SCHEMA_ID('rpt') IS NULL EXEC ('CREATE SCHEMA rpt');
GO

IF OBJECT_ID('gold.dim_date') IS NULL
CREATE TABLE gold.dim_date (
    date_key     int         NOT NULL CONSTRAINT pk_dim_date PRIMARY KEY,
    [date]       date        NOT NULL,
    [year]       smallint    NOT NULL,
    [month]      tinyint     NOT NULL,
    month_start  date        NOT NULL,
    month_name   varchar(3)  NOT NULL,
    day_name     varchar(3)  NOT NULL,
    day_of_week  tinyint     NOT NULL,
    week_start   date        NOT NULL,
    is_open      bit         NOT NULL
);
GO
IF OBJECT_ID('gold.dim_product') IS NULL
CREATE TABLE gold.dim_product (
    product_key  int          NOT NULL CONSTRAINT pk_dim_product PRIMARY KEY,
    section      varchar(5)   NOT NULL,
    product      nvarchar(60) NOT NULL,
    category     nvarchar(40) NOT NULL,
    CONSTRAINT uq_dim_product UNIQUE (section, product)
);
GO
IF OBJECT_ID('gold.dim_expense_item') IS NULL
CREATE TABLE gold.dim_expense_item (
    expense_item_key int          NOT NULL CONSTRAINT pk_dim_expense_item PRIMARY KEY,
    item             nvarchar(60) NOT NULL,
    category         nvarchar(40) NOT NULL,
    expense_class    varchar(10)  NOT NULL
        CONSTRAINT ck_expense_class CHECK (expense_class IN ('operating', 'people', 'owner', 'transfer'))
);
GO
IF OBJECT_ID('gold.dim_supplier') IS NULL
CREATE TABLE gold.dim_supplier (
    supplier_key int          NOT NULL CONSTRAINT pk_dim_supplier PRIMARY KEY,
    supplier     nvarchar(60) NOT NULL CONSTRAINT uq_dim_supplier UNIQUE
);
GO
IF OBJECT_ID('gold.dim_dq_rule') IS NULL
CREATE TABLE gold.dim_dq_rule (
    rule_id   varchar(30)   NOT NULL CONSTRAINT pk_dim_dq_rule PRIMARY KEY,
    severity  varchar(10)   NOT NULL CONSTRAINT ck_dq_severity CHECK (severity IN ('critical', 'warning', 'info')),
    title     nvarchar(100) NOT NULL,
    meaning   nvarchar(300) NOT NULL
);
GO

IF OBJECT_ID('gold.fact_grill_sales') IS NULL
CREATE TABLE gold.fact_grill_sales (
    date_key     int           NOT NULL CONSTRAINT fk_gs_date REFERENCES gold.dim_date (date_key),
    product_key  int           NOT NULL CONSTRAINT fk_gs_product REFERENCES gold.dim_product (product_key),
    station      varchar(10)   NOT NULL,
    quantity     decimal(10,2) NULL,
    amount       decimal(14,2) NOT NULL,
    source_sheet nvarchar(31)  NOT NULL,
    source_cell  varchar(10)   NOT NULL,
    INDEX ix_grill_sales (date_key, product_key)
);
GO
IF OBJECT_ID('gold.fact_expense') IS NULL
CREATE TABLE gold.fact_expense (
    date_key         int           NOT NULL CONSTRAINT fk_ex_date REFERENCES gold.dim_date (date_key),
    section          varchar(5)    NOT NULL,
    expense_item_key int           NOT NULL CONSTRAINT fk_ex_item REFERENCES gold.dim_expense_item (expense_item_key),
    quantity         decimal(10,2) NULL,
    quantity_unit    varchar(10)   NULL,
    amount           decimal(14,2) NOT NULL,
    source_sheet     nvarchar(31)  NOT NULL,
    source_cell      varchar(10)   NOT NULL,
    INDEX ix_expense (date_key, section, expense_item_key)
);
GO
IF OBJECT_ID('gold.fact_grill_cash_day') IS NULL
CREATE TABLE gold.fact_grill_cash_day (
    date_key            int           NOT NULL CONSTRAINT pk_cash_day PRIMARY KEY
                                      CONSTRAINT fk_cd_date REFERENCES gold.dim_date (date_key),
    opening_cash        decimal(14,2) NULL,
    sales               decimal(14,2) NOT NULL,
    cash_in             decimal(14,2) NOT NULL,
    expenses_paid       decimal(14,2) NOT NULL,
    cash_out            decimal(14,2) NOT NULL,
    savings             decimal(14,2) NOT NULL,
    closing_cash_typed  decimal(14,2) NULL,
    closing_cash_calc   decimal(14,2) NULL,
    previous_closing    decimal(14,2) NULL,
    cash_gap            decimal(14,2) NULL
);
GO
IF OBJECT_ID('gold.fact_bar_stock_week') IS NULL
CREATE TABLE gold.fact_bar_stock_week (
    week_key          int           NOT NULL CONSTRAINT fk_bs_week REFERENCES gold.dim_date (date_key),
    product_key       int           NOT NULL CONSTRAINT fk_bs_product REFERENCES gold.dim_product (product_key),
    unit_price        decimal(10,2) NOT NULL,
    opening_qty       decimal(10,2) NOT NULL,
    purchased_qty     decimal(10,2) NOT NULL,
    closing_qty       decimal(10,2) NOT NULL,
    sold_qty          decimal(10,2) NOT NULL,
    sold_amount       decimal(14,2) NOT NULL,
    sold_amount_typed decimal(14,2) NULL,
    closing_value     decimal(14,2) NOT NULL,
    source_sheet      nvarchar(31)  NOT NULL,
    source_cell       varchar(10)   NOT NULL,
    CONSTRAINT pk_bar_stock PRIMARY KEY (week_key, product_key)
);
GO
IF OBJECT_ID('gold.fact_bar_purchase') IS NULL
CREATE TABLE gold.fact_bar_purchase (
    date_key     int           NOT NULL CONSTRAINT fk_bp_date REFERENCES gold.dim_date (date_key),
    week_key     int           NOT NULL CONSTRAINT fk_bp_week REFERENCES gold.dim_date (date_key),
    supplier_key int           NOT NULL CONSTRAINT fk_bp_supplier REFERENCES gold.dim_supplier (supplier_key),
    amount       decimal(14,2) NOT NULL,
    source_sheet nvarchar(31)  NOT NULL,
    source_cell  varchar(10)   NOT NULL
);
GO
IF OBJECT_ID('gold.fact_bar_week') IS NULL
CREATE TABLE gold.fact_bar_week (
    week_key              int           NOT NULL CONSTRAINT pk_bar_week PRIMARY KEY
                                        CONSTRAINT fk_bw_week REFERENCES gold.dim_date (date_key),
    typed_revenue         decimal(14,2) NULL,
    typed_cogs            decimal(14,2) NULL,
    typed_gross_profit    decimal(14,2) NULL,
    typed_expenses        decimal(14,2) NULL,
    typed_net_profit      decimal(14,2) NULL,
    revenue_calc          decimal(14,2) NOT NULL,
    opening_stock_value   decimal(14,2) NOT NULL,
    closing_stock_value   decimal(14,2) NOT NULL,
    purchases_cost        decimal(14,2) NULL,
    purchases_source      varchar(30)   NOT NULL,
    cost_ratio            decimal(9,6)  NULL,
    cogs_owner_method     decimal(14,2) NULL,
    cogs_restated         decimal(14,2) NULL,
    gross_profit_restated decimal(14,2) NULL,
    operating_expenses    decimal(14,2) NOT NULL,
    net_profit_restated   decimal(14,2) NULL,
    breakage_amount       decimal(14,2) NOT NULL,
    owner_withdrawals     decimal(14,2) NOT NULL,
    date_source           varchar(40)   NOT NULL
);
GO
IF OBJECT_ID('gold.kpi_week') IS NULL
CREATE TABLE gold.kpi_week (
    week_key           int           NOT NULL CONSTRAINT fk_kw_week REFERENCES gold.dim_date (date_key),
    section            varchar(5)    NOT NULL,
    revenue            decimal(14,2) NOT NULL,
    cost_of_goods      decimal(14,2) NULL,
    operating_expenses decimal(14,2) NOT NULL,
    people_payments    decimal(14,2) NOT NULL,
    owner_withdrawals  decimal(14,2) NOT NULL,
    days_recorded      smallint      NOT NULL,
    operating_profit   decimal(14,2) NULL,
    net_after_people   decimal(14,2) NULL,
    days_open          smallint      NULL,
    CONSTRAINT pk_kpi_week PRIMARY KEY (week_key, section)
);
GO
IF OBJECT_ID('gold.kpi_month') IS NULL
CREATE TABLE gold.kpi_month (
    month_key          int           NOT NULL CONSTRAINT fk_km_month REFERENCES gold.dim_date (date_key),
    section            varchar(5)    NOT NULL,
    revenue            decimal(14,2) NOT NULL,
    cost_of_goods      decimal(14,2) NULL,
    operating_expenses decimal(14,2) NOT NULL,
    people_payments    decimal(14,2) NOT NULL,
    owner_withdrawals  decimal(14,2) NOT NULL,
    days_recorded      smallint      NOT NULL,
    operating_profit   decimal(14,2) NULL,
    net_after_people   decimal(14,2) NULL,
    days_open          smallint      NULL,
    CONSTRAINT pk_kpi_month PRIMARY KEY (month_key, section)
);
GO
IF OBJECT_ID('gold.fact_dq_issue') IS NULL
CREATE TABLE gold.fact_dq_issue (
    issue_id     int           NOT NULL CONSTRAINT pk_dq_issue PRIMARY KEY,
    rule_id      varchar(30)   NOT NULL CONSTRAINT fk_dq_rule REFERENCES gold.dim_dq_rule (rule_id),
    section      varchar(5)    NOT NULL,
    date_key     int           NOT NULL CONSTRAINT fk_dq_date REFERENCES gold.dim_date (date_key),
    item         nvarchar(60)  NOT NULL,
    expected     decimal(14,2) NULL,
    actual       decimal(14,2) NULL,
    [difference] decimal(14,2) NULL,
    detail       nvarchar(400) NOT NULL,
    source_sheet nvarchar(31)  NOT NULL,
    source_cell  varchar(10)   NOT NULL
);
GO
IF OBJECT_ID('gold.etl_run') IS NULL
CREATE TABLE gold.etl_run (
    run_id      int IDENTITY(1, 1) NOT NULL CONSTRAINT pk_etl_run PRIMARY KEY,
    loaded_at   datetime2(0)  NOT NULL CONSTRAINT df_loaded_at DEFAULT SYSUTCDATETIME(),
    source_file nvarchar(260) NOT NULL,
    rows_loaded int           NOT NULL,
    dq_critical int           NOT NULL
);
GO
