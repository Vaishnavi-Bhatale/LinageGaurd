from parser import parse_query


def test_update_where_clause_is_kept_and_simple_equalities_extracted():
    parsed = parse_query(
        "UPDATE orders SET status = 'shipped' WHERE id = 1 AND status = 'confirmed'"
    )

    assert parsed["where_clause"] == "id = 1 AND status = 'confirmed'"
    assert parsed["where_equalities"] == {"id": 1, "status": "confirmed"}


def test_complex_where_has_no_simple_equalities_but_keeps_clause():
    parsed = parse_query("SELECT * FROM orders WHERE id > 0 OR status = 'paid'")

    assert parsed["where_clause"] == "id > 0 OR status = 'paid'"
    assert parsed["where_equalities"] == {}


def test_delete_without_where_has_none():
    parsed = parse_query("DELETE FROM orders")

    assert parsed["where_clause"] is None
    assert parsed["where_equalities"] == {}
    assert parsed["columns"] == []
