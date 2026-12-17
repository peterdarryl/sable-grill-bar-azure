/* What Power BI and ad-hoc queries read. Business rules stay in the pipeline, not here. */

CREATE OR ALTER VIEW rpt.business_month AS
SELECT
    d.[date] AS month_start,
    SUM(revenue) AS revenue,
    SUM(CASE WHEN section = 'GRILL' THEN revenue END) AS grill_revenue,
    SUM(CASE WHEN section = 'BAR' THEN revenue END) AS bar_revenue,
    SUM(cost_of_goods) AS cost_of_goods,
    SUM(operating_expenses) AS operating_expenses,
    SUM(operating_profit) AS operating_profit,
    SUM(operating_profit) / NULLIF(SUM(revenue), 0) AS operating_margin
FROM gold.kpi_month AS k
INNER JOIN gold.dim_date AS d ON d.date_key = k.month_key
GROUP BY d.[date];
GO

CREATE OR ALTER VIEW rpt.grill_weekday AS
SELECT
    d.day_of_week,
    d.day_name,
    COUNT(*) AS days_recorded,
    AVG(c.sales) AS average_sales
FROM gold.fact_grill_cash_day AS c
INNER JOIN gold.dim_date AS d ON d.date_key = c.date_key
GROUP BY d.day_of_week, d.day_name;
GO

CREATE OR ALTER VIEW rpt.bar_profit_check AS
SELECT
    d.[date] AS week_start,
    w.typed_net_profit,
    w.net_profit_restated,
    w.typed_net_profit - w.net_profit_restated AS overstated_by,
    w.purchases_source
FROM gold.fact_bar_week AS w
INNER JOIN gold.dim_date AS d ON d.date_key = w.week_key;
GO

CREATE OR ALTER VIEW rpt.data_quality AS
SELECT
    i.issue_id,
    d.[date],
    i.section,
    r.severity,
    r.title,
    i.item,
    i.expected,
    i.actual,
    i.[difference],
    i.detail,
    i.source_sheet,
    i.source_cell,
    r.meaning
FROM gold.fact_dq_issue AS i
INNER JOIN gold.dim_dq_rule AS r ON r.rule_id = i.rule_id
INNER JOIN gold.dim_date AS d ON d.date_key = i.date_key;
GO
