import platform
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


def test_simd_distance_odd_dimensions_and_int8_extremes(db):
    """Verify float32 and int8 L2/cosine parity across odd/tail dims and INT8_MIN/MAX."""
    dims = [1, 3, 7, 8, 15, 16, 17, 31, 32, 33, 47, 63, 64, 65, 127, 128, 129, 384]
    for dim in dims:
        fa = [math.sin(i * 1.13 + dim) for i in range(dim)]
        fb = [math.cos(i * 0.71 - dim) for i in range(dim)]
        ba = struct.pack(f"<{dim}f", *fa)
        bb = struct.pack(f"<{dim}f", *fb)

        exp_l2 = math.sqrt(sum((x - y) ** 2 for x, y in zip(fa, fb)))
        exp_cos = 1.0 - (
            sum(x * y for x, y in zip(fa, fb))
            / (math.sqrt(sum(x * x for x in fa)) * math.sqrt(sum(y * y for y in fb)))
        )
        got_l2 = db.execute("SELECT vec_distance_l2(?, ?)", (ba, bb)).fetchone()[0]
        got_cos = db.execute("SELECT vec_distance_cosine(?, ?)", (ba, bb)).fetchone()[0]
        assert abs(got_l2 - exp_l2) <= max(1e-4, 1e-5 * exp_l2)
        assert abs(got_cos - exp_cos) <= 1e-4

        ia = [-128 if (i % 3 == 0) else (127 if (i % 3 == 1) else ((i * 37) % 255) - 128) for i in range(dim)]
        ib = [127 if (i % 3 == 0) else (-128 if (i % 3 == 1) else ((i * 53) % 255) - 128) for i in range(dim)]
        iba = struct.pack(f"<{dim}b", *ia)
        ibb = struct.pack(f"<{dim}b", *ib)

        exp_i8_l2 = math.sqrt(sum((x - y) ** 2 for x, y in zip(ia, ib)))
        exp_i8_cos = 1.0 - (
            sum(x * y for x, y in zip(ia, ib))
            / (math.sqrt(sum(x * x for x in ia)) * math.sqrt(sum(y * y for y in ib)))
        )
        got_i8_l2 = db.execute(
            "SELECT vec_distance_l2(vec_int8(?), vec_int8(?))", (iba, ibb)
        ).fetchone()[0]
        got_i8_cos = db.execute(
            "SELECT vec_distance_cosine(vec_int8(?), vec_int8(?))", (iba, ibb)
        ).fetchone()[0]
        assert abs(got_i8_l2 - exp_i8_l2) <= max(1e-3, 1e-5 * exp_i8_l2)
        assert abs(got_i8_cos - exp_i8_cos) <= 1e-4


@pytest.mark.skipif(
    platform.machine().lower() not in ("x86_64", "amd64"),
    reason="ARM64 NEON 64-bit accumulation is addressed separately in #377",
)
def test_int8_large_dimension_no_overflow(db):
    """Verify 64-bit strip accumulation prevents 32-bit sum overflow on large int8 vectors."""
    for dim in (70000, 270000, 530000):
        a = bytes([0x80]) * dim  # -128
        b = bytes([0x7F]) * dim  # +127 -> diff = 255, product = -16256
        exp_l2 = math.sqrt(dim * 255 * 255)
        got_l2 = db.execute(
            "SELECT vec_distance_l2(vec_int8(?), vec_int8(?))", (a, b)
        ).fetchone()[0]
        got_cos = db.execute(
            "SELECT vec_distance_cosine(vec_int8(?), vec_int8(?))", (a, b)
        ).fetchone()[0]
        assert abs(got_l2 - exp_l2) <= 0.01 * exp_l2
        assert abs(got_cos - 2.0) <= 0.01
