import pytest


# DELETE and UPDATE statements whose WHERE clause is a KNN query.
# SQLite collects the target rows with xRowid, so the KNN cursor must
# report rowids, and xColumn must honor sqlite3_vtab_nochange() for
# vector columns that the UPDATE does not touch.


def _setup(db, vector_type, primary_key):
    pk_decl = "" if primary_key == "rowid" else "id text primary key, "
    db.execute(
        f"create virtual table v using vec0({pk_decl}e {vector_type}[8], n integer)"
    )
    for i in range(1, 6):
        key = i if primary_key == "rowid" else str(i)
        if vector_type == "float":
            vec = "[" + ",".join([str(i)] * 8) + "]"
            expr = "?"
        elif vector_type == "int8":
            vec = "[" + ",".join([str(i)] * 8) + "]"
            expr = "vec_int8(?)"
        else:
            vec = bytes([i])
            expr = "vec_bit(?)"
        db.execute(
            f"insert into v({primary_key}, e, n) values (?, {expr}, 0)", [key, vec]
        )


def _query(vector_type):
    if vector_type == "float":
        return "?", "[1,1,1,1,1,1,1,1]"
    if vector_type == "int8":
        return "vec_int8(?)", "[1,1,1,1,1,1,1,1]"
    return "vec_bit(?)", bytes([1])


def _rows(db, primary_key):
    return [tuple(r) for r in db.execute(f"select {primary_key}, n from v order by 1")]


@pytest.mark.parametrize("primary_key", ["rowid", "id"])
def test_knn_delete(db, primary_key):
    _setup(db, "float", primary_key)
    expr, q = _query("float")
    db.execute(f"delete from v where e match {expr} and k = 2", [q])
    assert [r[0] for r in _rows(db, primary_key)] == (
        [3, 4, 5] if primary_key == "rowid" else ["3", "4", "5"]
    )
    # remaining rows are still searchable
    knn = db.execute(
        f"select {primary_key} from v where e match {expr} and k = 5", [q]
    ).fetchall()
    assert len(knn) == 3


@pytest.mark.parametrize("primary_key", ["rowid", "id"])
def test_knn_delete_distance_constraint(db, primary_key):
    _setup(db, "float", primary_key)
    expr, q = _query("float")
    # distances from [1]*8 are 0, sqrt(8), 2*sqrt(8), ...
    db.execute(
        f"delete from v where e match {expr} and k = 5 and distance < 3", [q]
    )
    assert [r[0] for r in _rows(db, primary_key)] == (
        [3, 4, 5] if primary_key == "rowid" else ["3", "4", "5"]
    )


@pytest.mark.parametrize("vector_type", ["float", "int8", "bit"])
@pytest.mark.parametrize("primary_key", ["rowid", "id"])
def test_knn_update_metadata(db, vector_type, primary_key):
    _setup(db, vector_type, primary_key)
    expr, q = _query(vector_type)
    before = db.execute(f"select {primary_key}, e from v order by 1").fetchall()
    db.execute(f"update v set n = 99 where e match {expr} and k = 1", [q])
    first = 1 if primary_key == "rowid" else "1"
    assert _rows(db, primary_key)[0] == (first, 99)
    assert all(r[1] == 0 for r in _rows(db, primary_key)[1:])
    # vectors are left untouched by a metadata-only update
    after = db.execute(f"select {primary_key}, e from v order by 1").fetchall()
    assert [tuple(r) for r in after] == [tuple(r) for r in before]
