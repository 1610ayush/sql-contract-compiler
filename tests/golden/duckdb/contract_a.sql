WITH "base" AS (
  SELECT
    CASE WHEN COUNT(*) FILTER (WHERE "fact_sales"."channel" = 'Online') = 0 THEN 0 ELSE SUM("fact_sales"."revenue") FILTER (WHERE "fact_sales"."channel" = 'Online') END AS "online_rev",
    CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM("fact_sales"."revenue") END AS "total_revenue"
  FROM "fact_sales"
  LEFT JOIN "dim_calendar" ON "fact_sales"."order_date" = "dim_calendar"."date"
  WHERE "dim_calendar"."fiscal_year" = 2026
)
SELECT "online_rev", "total_revenue"
FROM "base"
