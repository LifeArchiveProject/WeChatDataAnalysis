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
        source.execute("CREATE TABLE messages (local_id INTEGER, message_content TEXT, packed_info_data BLOB)")
        output.execute("CREATE TABLE messages (local_id INTEGER PRIMARY KEY, message_content TEXT, packed_info_data BLOB)")
        yield source, output


def _seed(source, ids):
    source.executemany(
        "INSERT INTO messages VALUES (?, ?, ?)",
        ((i, f"text {i}", b"packed") for i in ids),
    )
    source.commit()


def _sync(source, output, *, max_scan=50, backfill_limit=0, name2id_synced=True):
    def read_page(limit, offset):
        rows = source.execute(
            "SELECT *, 2 AS real_sender_id, 'sender' AS sender_username FROM messages "
            "ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [dict(row) for row in rows]

    watermark = output.execute("SELECT COALESCE(MAX(local_id), 0) FROM messages").fetchone()[0]
    pages = chat._iter_realtime_message_pages(
        read_page, max_local_id=watermark, max_scan=max_scan, backfill_limit=backfill_limit
    )
    return chat._write_realtime_message_pages(
        output, pages, table_name="messages", account_name="self", name2id_synced=name2id_synced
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

    scanned, inserted, _, newest = _sync(source, output, name2id_synced=False)

    assert (scanned, inserted, newest["local_id"]) == (102, 100, 100)
    assert _ids(output) == list(range(1, 101))
    assert output.execute("SELECT user_name FROM Name2Id ORDER BY rowid").fetchall() == [("self",), ("sender",)]


def test_distinct_ids_in_a_page_are_kept_even_if_out_of_order(databases):
    source, output = databases
    _seed(source, [1, 3, 2, 2, 4])

    _, inserted, _, newest = _sync(source, output)

    assert (inserted, newest["local_id"]) == (4, 4)
    assert _ids(output) == [1, 2, 3, 4]


@pytest.mark.parametrize("second_page", [range(1, 51), range(51, 101)], ids=["repeated", "newer"])
def test_pages_without_older_messages_abort_without_advancing(databases, second_page):
    source, output = databases
    _seed(source, [*second_page, *range(1, 51)])

    with pytest.raises(ValueError, match="did not advance"):
        _sync(source, output)

    assert _ids(output) == []


def test_invalid_id_cannot_end_a_backlog(databases):
    source, output = databases
    _seed(source, [1, None, *range(2, 52)])

    with pytest.raises(ValueError, match="local_id"):
        _sync(source, output)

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
