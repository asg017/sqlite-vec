import sqlite3
from helpers import exec, vec0_shadow_table_contents


def test_constructor_limit(db, snapshot):
    assert exec(
        db,
        """
        create virtual table v using vec0(
          p1 int partition key,
          p2 int partition key,
          p3 int partition key,
          p4 int partition key,
          p5 int partition key,
          v float[1]
        )
      """,
    ) == snapshot(name="max 4 partition keys")


def test_normal(db, snapshot):
    db.execute(
        "create virtual table v using vec0(p1 int partition key, a float[1], chunk_size=8)"
    )

    db.execute("insert into v(rowid, p1, a) values (1, 100, X'11223344')")
    assert vec0_shadow_table_contents(db, "v") == snapshot(name="1 row")
    db.execute("insert into v(rowid, p1, a) values (2, 100, X'44556677')")
    assert vec0_shadow_table_contents(db, "v") == snapshot(name="2 rows, same parition")
    db.execute("insert into v(rowid, p1, a) values (3, 200, X'8899aabb')")
    assert vec0_shadow_table_contents(db, "v") == snapshot(name="3 rows, 2 partitions")


def test_types(db, snapshot):
    db.execute(
        "create virtual table v using vec0(p1 int partition key, a float[1], chunk_size=8)"
    )

    # EVIDENCE-OF: V11454_28292
    assert exec(
        db, "insert into v(p1, a) values(?, ?)", ["not int", b"\x11\x22\x33\x44"]
    ) == snapshot(name="1. raises type error")

    assert vec0_shadow_table_contents(db, "v") == snapshot(name="2. empty DB")

    # but allow NULLs
    assert exec(
        db, "insert into v(p1, a) values(?, ?)", [None, b"\x11\x22\x33\x44"]
    ) == snapshot(name="3. allow nulls")

    assert vec0_shadow_table_contents(db, "v") == snapshot(
        name="4. show NULL partition key"
    )


def test_updates(db, snapshot):
    db.execute(
        "create virtual table v using vec0(p text partition key, a float[1], chunk_size=8)"
    )

    db.execute(
        "insert into v(rowid, p, a) values (?, ?, ?)", [1, "a", b"\x11\x11\x11\x11"]
    )
    db.execute(
        "insert into v(rowid, p, a) values (?, ?, ?)", [2, "a", b"\x22\x22\x22\x22"]
    )
    db.execute(
        "insert into v(rowid, p, a) values (?, ?, ?)", [3, "a", b"\x33\x33\x33\x33"]
    )

    assert exec(db, "select * from v") == snapshot(name="1. Initial dataset")
    assert exec(db, "update v set p = ? where rowid = ?", ["new", 1]) == snapshot(
        name="2. update #1"
    )


class Row:
    def __init__(self):
        pass

    def __repr__(self) -> str:
        return repr()




def test_null_partition_reuses_chunk(db):
    # NULL partition values are accepted on INSERT, so rows sharing a NULL
    # partition value should fill the same chunk instead of allocating a new
    # chunk per row.
    db.execute(
        "create virtual table v using vec0(p1 int partition key, a float[1], chunk_size=8)"
    )
    for i in range(1, 6):
        db.execute("insert into v(rowid, p1, a) values (?, 100, X'11223344')", [i])
    for i in range(6, 11):
        db.execute("insert into v(rowid, p1, a) values (?, NULL, X'11223344')", [i])

    partitions = db.execute("select partition00 from v_chunks").fetchall()
    assert sorted(r[0] is None for r in partitions) == [False, True]
    assert db.execute(
        "select count(distinct chunk_id) from v_rowids where rowid > 5"
    ).fetchone()[0] == 1


def test_null_partition_multiple_keys_reuses_chunk(db):
    db.execute(
        "create virtual table v using vec0(p1 int partition key, p2 text partition key, a float[1], chunk_size=8)"
    )
    for i in range(1, 6):
        db.execute("insert into v(rowid, p1, p2, a) values (?, 1, NULL, X'11223344')", [i])
    for i in range(6, 11):
        db.execute("insert into v(rowid, p1, p2, a) values (?, 1, 'x', X'11223344')", [i])
    for i in range(11, 16):
        db.execute("insert into v(rowid, p1, p2, a) values (?, NULL, NULL, X'11223344')", [i])

    assert db.execute("select count(*) from v_chunks").fetchone()[0] == 3
    assert db.execute(
        "select count(*) from v where p1 = 1 and p2 = 'x'"
    ).fetchone()[0] == 5
