import pytest
from nodetrust_storage.query_console import read_query


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM entities",
        "SELECT 1; DELETE FROM entities",
        "WITH x AS (DELETE FROM entities RETURNING *) SELECT * FROM x",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT * INTO changed FROM entities",
        "SELECT * FROM pg_catalog.pg_authid",
        "SELECT * FROM entities FOR UPDATE",
        "SELECT public.commit_claimset('{}'::jsonb)",
    ],
)
def test_rejects_write_and_privileged_sql(query: str) -> None:
    with pytest.raises(ValueError):
        read_query(query, 100)


def test_allows_bounded_analyst_aggregation() -> None:
    query = read_query("SELECT type, count(*) FROM entities GROUP BY type", 10)
    assert query.endswith("LIMIT 11")
    assert "COUNT(*)" in query
