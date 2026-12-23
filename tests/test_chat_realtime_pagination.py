import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from wechat_decrypt_tool.routers import chat


@pytest.fixture
def databases(tmp_path: Path):
    with (
        closing(sqlite3.connect(tmp_path / "source.db")) as source,
        closing(sqlite3.connect(tmp_path / "output.db")) as output,
    ):
        source.row_factory = sqlite3.Row
        source.execute(
            "CREATE TABLE messages (local_id INTEGER, message_content TEXT, packed_info_data BLOB, "
            "server_id INTEGER, local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER DEFAULT 2, "
            "create_time INTEGER, compress_content BLOB)"
        )
        source.execute("CREATE INDEX messages_by_id ON messages(local_id)")
        source.execute("CREATE TABLE Name2Id (user_name TEXT)")
        source.execute("INSERT INTO Name2Id(rowid, user_name) VALUES (2, 'sender')")
        output.execute("CREATE TABLE messages (local_id INTEGER PRIMARY KEY, message_content TEXT, packed_info_data BLOB)")
        yield source, output


def _seed(source, ids):
    source.executemany(
        "INSERT INTO messages(local_id, message_content, packed_info_data, create_time, sort_seq) VALUES (?, ?, ?, ?, ?)",
        ((i, f"text {i}", b"packed", t, t) for t, i in enumerate(ids, 1)),
    )
    source.commit()


def _sync(source, output, *, max_scan=50, backfill_limit=0, name2id_synced=True, table_name="messages", cursor=None):
    def query(sql):
        return [dict(row) for row in source.execute(sql)]

    if cursor is None:
        read_page = chat._realtime_message_page_reader(table_name, query)
    else:
        # Preserve deliberately overlapping or stalled pages supplied in input order.
        def read_page(limit, before):
            return [dict(row) for row in cursor.fetchmany(limit)]

    table = chat._quote_ident(table_name)
    watermark = output.execute(f"SELECT COALESCE(MAX(local_id), 0) FROM {table}").fetchone()[0]
    pages = chat._iter_realtime_message_pages(
        read_page, max_local_id=watermark, max_scan=max_scan, backfill_limit=backfill_limit
    )
    return chat._write_realtime_message_pages(
        output, pages, table_name=table_name, account_name="self", name2id_synced=name2id_synced
    )


def _input_order(source):
    return source.execute(
        "SELECT m.*, n.user_name AS sender_username FROM messages m "
        "LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid ORDER BY m.rowid DESC"
    )


def _ids(output):
    return [row[0] for row in output.execute("SELECT local_id FROM messages ORDER BY local_id")]


def test_backlog_reaches_existing_row_before_advancing_max_id(databases, tmp_path):
    source, output = databases
    output.execute("INSERT INTO messages(local_id) VALUES (10)")
    output.commit()
    _seed(source, range(10, 516, 2))

    scanned, inserted, backfilled, newest = _sync(source, output)
    with closing(sqlite3.connect(tmp_path / "output.db")) as reopened:
        assert _ids(reopened) == list(range(10, 516, 2))
        retry = _sync(source, reopened)

    assert (scanned, inserted, backfilled) == (253, 252, 0)
    assert (newest["local_id"], newest["message_content"]) == (514, "text 514")
    assert retry[1:] == (0, 0, None)


@pytest.mark.parametrize("count", [0, 50, 100, 101])
def test_empty_output_stops_at_end_of_source(databases, count):
    source, output = databases
    _seed(source, range(1, count + 1))

    scanned, inserted, backfilled, newest = _sync(source, output)

    assert _ids(output) == list(range(1, count + 1))
    assert (scanned, inserted, backfilled) == (count, count, 0)
    assert (newest["local_id"] if newest else None) == (count or None)


def test_overlapping_pages_insert_each_message_once(databases):
    source, output = databases
    _seed(source, [*range(1, 53), *range(51, 101)])

    scanned, inserted, _, newest = _sync(source, output, name2id_synced=False, cursor=_input_order(source))

    assert (scanned, inserted, newest["local_id"]) == (102, 100, 100)
    assert _ids(output) == list(range(1, 101))
    assert output.execute("SELECT user_name FROM Name2Id ORDER BY rowid").fetchall() == [("self",), ("sender",)]


def test_distinct_ids_in_a_page_are_kept_even_if_out_of_order(databases):
    source, output = databases
    _seed(source, [1, 3, 2, 2, 4])

    _, inserted, _, newest = _sync(source, output, cursor=_input_order(source))

    assert (inserted, newest["local_id"]) == (4, 4)
    assert _ids(output) == [1, 2, 3, 4]


@pytest.mark.parametrize("second_page", [range(1, 51), range(51, 101)], ids=["repeated", "newer"])
def test_pages_without_older_messages_abort_without_advancing(databases, second_page):
    source, output = databases
    _seed(source, [*second_page, *range(1, 51)])

    with pytest.raises(ValueError, match="did not advance"):
        _sync(source, output, cursor=_input_order(source))

    assert _ids(output) == []


@pytest.mark.parametrize("input_order", [False, True], ids=["table", "late-invalid-id"])
def test_invalid_id_cannot_end_a_backlog(databases, input_order):
    source, output = databases
    _seed(source, [1, None, *range(2, 52)])

    with pytest.raises(ValueError, match="local_id"):
        _sync(source, output, cursor=_input_order(source) if input_order else None)

    assert _ids(output) == []


def test_late_read_failure_rolls_back_and_allows_retry(databases):
    source, output = databases
    output.execute("INSERT INTO messages(local_id) VALUES (1)")
    output.commit()
    _seed(source, range(1, 132))
    source.execute("ALTER TABLE messages RENAME TO records")
    source.execute(
        "CREATE VIEW messages AS SELECT rowid, local_id, "
        "CASE WHEN local_id = 25 THEN abs(-9223372036854775808) ELSE message_content END AS message_content "
        "FROM records"
    )

    with pytest.raises(sqlite3.OperationalError, match="integer overflow"):
        _sync(source, output, name2id_synced=False)

    assert _ids(output) == [1]
    assert output.execute("SELECT user_name FROM Name2Id").fetchall() == []
    source.execute("DROP VIEW messages")
    source.execute("ALTER TABLE records RENAME TO messages")
    _sync(source, output, name2id_synced=False)
    assert _ids(output) == list(range(1, 132))


@pytest.mark.parametrize("rejection", ["ABORT, 'rejected'", "IGNORE"])
def test_late_write_failure_rolls_back_all_pages(databases, rejection):
    source, output = databases
    _seed(source, range(1, 121))
    output.execute(
        "CREATE TRIGGER reject_row BEFORE INSERT ON messages WHEN NEW.local_id = 12 "
        f"BEGIN SELECT RAISE({rejection}); END"
    )

    with pytest.raises(sqlite3.IntegrityError):
        _sync(source, output)

    assert _ids(output) == []
    output.execute("DROP TRIGGER reject_row")
    _sync(source, output)
    assert _ids(output) == list(range(1, 121))


def test_sender_fallback_cannot_continue_after_sqlite_rolled_back_messages(databases):
    source, output = databases
    _seed(source, range(1, 121))
    output.execute("CREATE TABLE Name2Id (user_name TEXT, is_session INTEGER)")
    output.execute(
        "CREATE TRIGGER reject_sender BEFORE INSERT ON Name2Id WHEN EXISTS (SELECT 1 FROM messages) "
        "BEGIN SELECT RAISE(ROLLBACK, 'sender rejected'); END"
    )

    with pytest.raises(sqlite3.IntegrityError, match="sender rejected"):
        _sync(source, output, name2id_synced=False)

    assert _ids(output) == []


def test_backfill_budget_spans_pages_and_preserves_existing_data(databases):
    source, output = databases
    _seed(source, range(1, 208))
    output.executemany("INSERT INTO messages(local_id) VALUES (?)", [(5,), (6,), (7,), (8,)])
    output.execute("UPDATE messages SET packed_info_data = ? WHERE local_id = 7", (b"keep",))
    output.commit()

    scanned, inserted, backfilled, newest = _sync(source, output, max_scan=205, backfill_limit=3)

    assert (scanned, inserted, backfilled, newest["local_id"]) == (205, 199, 2, 207)
    assert output.execute("SELECT packed_info_data FROM messages WHERE local_id <= 8 ORDER BY local_id").fetchall() == [
        (None,), (b"packed",), (b"keep",), (b"packed",)
    ]


def test_new_ids_after_saved_id(databases):
    source, output = databases
    output.execute("INSERT INTO messages(local_id) VALUES (10)")
    output.commit()
    _seed(source, [11, 12, 10, *range(13, 213)])
    for _ in range(2):
        _sync(source, output, max_scan=200, backfill_limit=200)
    assert _ids(output) == list(range(10, 213))


def test_disjoint_pages_with_lower_id_on_first_page(databases):
    source, output = databases
    _seed(source, [*range(2, 13), 1, *range(13, 212)])
    _sync(source, output, max_scan=200, backfill_limit=200)
    assert _ids(output) == list(range(1, 212))


def test_preview_uses_time_sequence_and_id_across_pages(databases):
    source, output = databases
    _seed(source, [*range(202, 0, -1), 203])
    source.execute("UPDATE messages SET create_time = 500, sort_seq = 10 WHERE local_id IN (2, 3, 101)")
    source.execute("UPDATE messages SET sort_seq = 11 WHERE local_id IN (2, 3)")
    source.execute("UPDATE messages SET sort_seq = 999 WHERE local_id = 203")
    source.commit()

    _, inserted, _, newest = _sync(source, output)

    assert inserted == 203
    assert _ids(output) == list(range(1, 204))
    assert (newest["local_id"], newest["message_content"], newest["sender_username"]) == (3, "text 3", "sender")


def test_each_table_has_its_own_id_range_and_preview(databases):
    source, output = databases
    _seed(source, range(1, 131))
    source.execute("CREATE TABLE other AS SELECT * FROM messages WHERE local_id <= 92")
    source.execute("UPDATE other SET message_content = 'other', create_time = 999 WHERE local_id = 21")
    output.execute("CREATE TABLE other(local_id INTEGER PRIMARY KEY, message_content TEXT)")
    output.execute("INSERT INTO other VALUES (20, 'keep')")
    output.commit()

    assert _sync(source, output)[1] == 130
    _, inserted, _, newest = _sync(source, output, table_name="other")

    assert (inserted, newest["local_id"], newest["message_content"]) == (72, 21, "other")
    assert output.execute("SELECT local_id FROM other ORDER BY local_id").fetchall() == [(i,) for i in range(20, 93)]
    assert output.execute("SELECT message_content FROM messages WHERE local_id = 21").fetchone() == ("text 21",)
    assert _sync(source, output, table_name="other")[1:] == (0, 0, None)


@pytest.mark.parametrize("change", [
    "DROP TABLE Name2Id",
    "ALTER TABLE Name2Id RENAME COLUMN user_name TO unavailable",
    "ALTER TABLE messages DROP COLUMN real_sender_id",
])
def test_optional_fields_and_sender_mapping_can_be_absent(databases, change):
    source, output = databases
    _seed(source, range(1, 103))
    source.execute(change)
    source.execute("ALTER TABLE messages DROP COLUMN packed_info_data")
    source.execute("ALTER TABLE messages DROP COLUMN compress_content")
    source.commit()

    _, inserted, _, newest = _sync(source, output, name2id_synced=False)

    assert _ids(output) == list(range(1, 103))
    assert (inserted, newest["message_content"], newest["sender_username"]) == (102, "text 102", "")
    assert output.execute("SELECT user_name FROM Name2Id").fetchall() == [("self",)]


def test_ten_thousand_rows_are_read_once(databases):
    source, output = databases
    _seed(source, range(1, 10_001))
    source.execute("PRAGMA query_only = ON")
    statements = []
    returned = 0

    def count_row(cursor, values):
        nonlocal returned
        returned += 1
        return sqlite3.Row(cursor, values)

    source.set_trace_callback(statements.append)
    source.row_factory = count_row
    scanned, inserted, _, newest = _sync(source, output, max_scan=200, backfill_limit=200)

    assert _ids(output) == list(range(1, 10_001))
    assert (scanned, inserted, newest["local_id"]) == (10_000, 10_000, 10_000)
    assert returned == 10_000
    assert len(statements) == 51  # 50 full pages and an empty final page.
    assert all("OFFSET" not in sql.upper() for sql in statements)
