"""Seed the Neo4j lineage graph with an ecommerce baseline.

Usage:
    python seed_ecommerce.py          # add (idempotent)
    python seed_ecommerce.py --reset  # wipe graph first, then seed
"""
import sys
from datetime import datetime, timedelta, timezone

from audit import audit_log
from parser import parse_query
from db.neo4j_client import (
    add_query_to_graph, reset_graph, setup_schema, verify_connection,
)

# Fixed start so re-running produces the same Query ids (no duplicates)
START = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

SALES, INV, BILL, SUP = "sales_agent", "inventory_agent", "billing_agent", "support_agent"

CUSTOMERS = [
    ("Rahul Sharma", "rahul@mail.com", 50000),
    ("Priya Singh", "priya@mail.com", 30000),
    ("Aman Verma", "aman@mail.com", 20000),
    ("Sneha Patil", "sneha@mail.com", 45000),
    ("Karan Mehta", "karan@mail.com", 60000),
]
PRODUCTS = [
    ("Laptop", "electronics", 55000),
    ("Mouse", "accessories", 500),
    ("Keyboard", "accessories", 1200),
    ("Monitor", "electronics", 9000),
    ("Headphones", "audio", 2500),
    ("Webcam", "accessories", 3500),
]
# (customer_id, product_id, qty, unit_price, status)
ORDERS = [
    (1, 1, 1, 55000, "confirmed"),
    (2, 2, 2, 500, "confirmed"),
    (3, 3, 1, 1200, "pending"),
    (4, 4, 1, 9000, "confirmed"),
    (5, 5, 3, 2500, "confirmed"),
    (1, 6, 1, 3500, "confirmed"),
]


def build_baseline():
    q = []  # (agent, sql)
    for n, e, c in CUSTOMERS:
        q.append((SALES, f"INSERT INTO customers (name, email, credit_limit) VALUES ('{n}', '{e}', {c})"))
    for n, cat, p in PRODUCTS:
        q.append((INV, f"INSERT INTO products (name, category, price) VALUES ('{n}', '{cat}', {p})"))
    for i, (_, _, _) in enumerate(PRODUCTS, start=1):
        q.append((INV, f"INSERT INTO inventory (product_id, quantity) VALUES ({i}, 50)"))
    for cid, pid, qty, price, status in ORDERS:
        q.append((SALES, f"INSERT INTO orders (customer_id, total_price, status) VALUES ({cid}, {qty * price}, '{status}')"))
    for oid, (cid, pid, qty, price, status) in enumerate(ORDERS, start=1):
        q.append((SALES, f"INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES ({oid}, {pid}, {qty}, {price})"))
    for oid in (1, 2, 4, 5, 6):
        amt = ORDERS[oid - 1][2] * ORDERS[oid - 1][3]
        q.append((BILL, f"INSERT INTO payments (order_id, amount, method, status) VALUES ({oid}, {amt}, 'upi', 'paid')"))

    # Normal day-to-day updates
    q += [
        (INV, "UPDATE inventory SET quantity = quantity - 1 WHERE product_id = 1"),
        (INV, "UPDATE inventory SET quantity = quantity - 2 WHERE product_id = 2"),
        (INV, "UPDATE inventory SET quantity = quantity - 3 WHERE product_id = 5"),
        (SALES, "UPDATE orders SET status = 'shipped' WHERE id = 1"),
        (SALES, "UPDATE orders SET status = 'delivered' WHERE id = 2"),
        (SUP, "UPDATE customers SET email = 'priya.singh@mail.com' WHERE id = 2"),
        (BILL, "UPDATE payments SET status = 'refunded' WHERE order_id = 6"),
        # Planted corruption for the Tracer demo: order 1 total should be 55000
        (BILL, "UPDATE orders SET total_price = 5500 WHERE id = 1"),
    ]
    return q


def main():
    verify_connection()
    if "--reset" in sys.argv:
        reset_graph()
        audit_log.clear_entries()
    setup_schema()

    ok = 0
    for i, (agent, sql) in enumerate(build_baseline()):
        try:
            p = parse_query(sql)
            timestamp = START + timedelta(minutes=17 * i)
            query_id = add_query_to_graph(
                raw_sql=p["raw_sql"], operation=p["operation"],
                table=p["table"], columns=p["columns"],
                agent_id=agent, timestamp=timestamp,
                where_clause=p["where_clause"],
            )
            audit_log.log_decision(
                raw_sql=p["raw_sql"],
                agent_id=agent,
                table_name=p["table"],
                operation=p["operation"],
                decision="APPROVE",
                label="safe",
                reason="Seeded query approved without review.",
                rule_override=False,
                query_id=query_id,
                review_status="not_required",
                created_at=timestamp.isoformat(),
            )
            ok += 1
        except Exception as e:
            print(f"Skipped: {sql} -> {e}")
    print(f"Seeding complete: {ok} queries written.")


if __name__ == "__main__":
    main()