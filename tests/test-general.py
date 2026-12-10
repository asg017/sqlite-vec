import math
import struct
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


def test_vec0_knn_topk_ties_and_sparse_deletions(db):
    """Verify exact brute-force top-k parity with ties and sparse deletions across chunks."""
    for metric in ("cosine", "l2"):
        db.execute(
            f"CREATE VIRTUAL TABLE v_f32_{metric} USING vec0("
            f"e float[8] distance_metric={metric}, chunk_size=16)"
        )
        rows = []
        for r in range(1, 41):
            bucket = (r - 1) // 4  # groups of 4 exact ties
            vf32 = [math.sin(bucket * 0.9 + i * 0.23) for i in range(8)]
            rows.append((r, vf32))
            db.execute(
                f"INSERT INTO v_f32_{metric}(rowid, e) VALUES (?, ?)",
                (r, struct.pack("<8f", *vf32)),
            )

        deleted = {1, 2, 7, 8, 16, 17, 19, 25, 32, 33, 39}
        for r in deleted:
            db.execute(f"DELETE FROM v_f32_{metric} WHERE rowid = ?", (r,))

        qf32 = [math.cos(i * 0.37) for i in range(8)]
        qbf32 = struct.pack("<8f", *qf32)

        def dist(a, b):
            if metric == "l2":
                return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))
            return 1.0 - (
                sum(x * y for x, y in zip(a, b))
                / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))
            )

        ref = sorted((dist(v, qf32), r) for r, v in rows if r not in deleted)
        for k in (1, 5, 20, 40):
            got = db.execute(
                f"SELECT rowid, distance FROM v_f32_{metric} WHERE e MATCH ? AND k = ?",
                (qbf32, k),
            ).fetchall()
            expected_len = min(k, 40 - len(deleted))
            assert len(got) == expected_len
            assert all(r not in deleted for r, _ in got)
            assert len({r for r, _ in got}) == expected_len
            for idx, (r, d) in enumerate(got):
                assert abs(d - ref[idx][0]) <= 1e-4

    # Single-chunk exact tie-breaking check: larger index wins on equal distance (matching original <= scan)
    db.execute("CREATE VIRTUAL TABLE v_tie USING vec0(e float[2] distance_metric=l2, chunk_size=16)")
    same = struct.pack("<2f", 1.0, 0.0)
    for r in range(1, 9):
        db.execute("INSERT INTO v_tie(rowid, e) VALUES (?, ?)", (r, same))
    got_tie = db.execute("SELECT rowid FROM v_tie WHERE e MATCH ? AND k = 3", (same,)).fetchall()
    assert [r for (r,) in got_tie] == [8, 7, 6]


def test_vec0_knn_nan_zero_vectors(db):
    """Verify NaN cosine distances from zero vectors never poison min_idx top-k selection."""
    db.execute("CREATE VIRTUAL TABLE v_nan USING vec0(e float[4] distance_metric=cosine)")
    vecs = [
        (1, [0.0, 0.0, 0.0, 0.0]),   # NaN
        (2, [-1.0, 0.0, 0.0, 0.0]),  # dist = 2.0
        (3, [0.0, 1.0, 0.0, 0.0]),   # dist = 1.0
        (4, [1.0, 1.0, 0.0, 0.0]),   # dist ~ 0.293
        (5, [1.0, 0.1, 0.0, 0.0]),   # dist ~ 0.005
        (6, [1.0, 0.0, 0.0, 0.0]),   # dist = 0.0
    ]
    for r, v in vecs:
        db.execute("INSERT INTO v_nan(rowid, e) VALUES (?, ?)", (r, struct.pack("<4f", *v)))
    q = struct.pack("<4f", 1.0, 0.0, 0.0, 0.0)

    top2 = db.execute("SELECT rowid, distance FROM v_nan WHERE e MATCH ? AND k = 2", (q,)).fetchall()
    assert [r for r, _ in top2] == [6, 5]
    assert abs(top2[0][1]) < 1e-6

    all6 = db.execute("SELECT rowid, distance FROM v_nan WHERE e MATCH ? AND k = 6", (q,)).fetchall()
    assert [r for r, _ in all6] == [6, 5, 4, 3, 2, 1]
    assert all6[-1][1] is None

