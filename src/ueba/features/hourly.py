"""Hourly-grid rolling count over (h - window, h]; example feature used by the no-look-ahead test."""


def hourly_event_counts(con, table: str, window_hours: int = 24):
    """Return (user, hour, n) for every user x full hour from the user's first event hour to the table's last hour."""
    return con.execute(
        f"""
        WITH b AS (SELECT "user", date_trunc('hour', min(ts)) AS h0, (SELECT date_trunc('hour', max(ts)) FROM {table}) AS h1
                   FROM {table} GROUP BY 1),
        grid AS (SELECT "user", unnest(generate_series(h0, h1, INTERVAL 1 HOUR)) AS h FROM b)
        SELECT g."user", g.h, count(e.ts) AS n
        FROM grid g LEFT JOIN {table} e
          ON e."user" = g."user" AND e.ts > g.h - INTERVAL {int(window_hours)} HOUR AND e.ts <= g.h
        GROUP BY 1, 2 ORDER BY 1, 2
        """
    ).fetchall()
