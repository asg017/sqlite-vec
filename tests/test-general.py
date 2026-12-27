import sqlite3
import pytest
from helpers import exec


@pytest.mark.skipif(
    sqlite3.sqlite_version_info[1] < 37,
    reason="pragma_table_list was added in SQLite 3.37",
)
def test_shadow(db, snapshot):
    db.execute(
        "create virtual table v using vec0(a float[1], partition text partition key, metadata text, +name text, chunk_size=8)"
    )
    assert exec(db, "select * from sqlite_master order by name") == snapshot()
    assert (
        exec(db, "select * from pragma_table_list where type = 'shadow' order by name") == snapshot()
    )

    db.execute("drop table v;")
    assert (
        exec(db, "select * from pragma_table_list where type = 'shadow' order by name") == snapshot()
    )


def test_info(db, snapshot):
    db.execute("create virtual table v using vec0(a float[1])")
    assert exec(db, "select key, typeof(value) from v_info order by 1") == snapshot()


def test_command_column_name_conflict(db):
    """Table name matching a column name should error (command column conflict)."""
    # This would conflict: hidden command column 'embeddings' vs vector column 'embeddings'
    with pytest.raises(sqlite3.OperationalError, match="conflicts with table name"):
        db.execute(
            "create virtual table embeddings using vec0(embeddings float[4])"
        )

    # Different names should work fine
    db.execute("create virtual table t using vec0(embeddings float[4])")


def test_get_chunk_position_prepare_failure_no_segfault(db):
    """Regression test for #395: prepare failure in vec0_get_chunk_position must not NULL-deref."""
    db.execute("create virtual table v using vec0(e float[2])")
    db.execute("insert into v(rowid, e) values (1, '[1, 2]')")
    db.commit()

    def interrupt_now(x):
        db.interrupt()
        return x

    db.create_function("interrupt_now", 1, interrupt_now)
    with pytest.raises(sqlite3.OperationalError) as exc_info:
        db.execute("delete from v where rowid = interrupt_now(1)")
    assert exc_info.value.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT

    # Row must still be intact and the connection must remain usable
    row = db.execute("select rowid, vec_to_json(e) from v where rowid = 1").fetchone()
    assert row is not None
    assert row[0] == 1


def test_get_chunk_position_missing_rowids_no_segfault(db):
    """Regression test for #395: missing _rowids shadow table must error cleanly, not SIGSEGV."""
    db.execute("create virtual table v using vec0(e float[2])")
    db.execute("insert into v(rowid, e) values (1, '[1, 2]')")
    db.commit()
    db.execute("drop table v_rowids")
    with pytest.raises(sqlite3.OperationalError):
        db.execute("select e from v where rowid = 1").fetchall()


