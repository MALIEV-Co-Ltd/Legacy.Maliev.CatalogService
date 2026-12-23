"""Prove the negative fixture differs only by its specified removed PLA/White row."""
import hashlib
import json

TABLES = ("Materials", "Groups", "Colors", "Finishes", "ColorLinks", "FinishLinks", "SupplierLinks")
def _normalized(obj):
    if not isinstance(obj, dict) or set(obj) != set(TABLES):
        raise ValueError("snapshot did not cover all seven fixture tables")
    result = {}
    for table in TABLES:
        rows = obj[table]
        if not isinstance(rows, list):
            raise ValueError("table must be a complete list")
        ids = set()
        for row in rows:
            if not isinstance(row, dict) or type(row.get("Id")) is not int or row["Id"] in ids:
                raise ValueError("invalid or repeated row identity")
            ids.add(row["Id"])
        result[table] = sorted(rows, key=lambda row: row["Id"])
    return result

def _serialize(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":")).encode()

def fixture_digests(healthy_before, healthy_after, drift_before, drift_after):
    hb, ha, db, da = map(_normalized, (healthy_before, healthy_after, drift_before, drift_after))
    if _serialize(hb) != _serialize(ha) or _serialize(db) != _serialize(da):
        raise ValueError("startup changed a fixture")
    mids = [r["Id"] for r in hb["Materials"] if r.get("Name") == "PLA"]
    cids = [r["Id"] for r in hb["Colors"] if r.get("Name") == "White"]
    if len(mids) != 1 or len(cids) != 1:
        raise ValueError("seed target not unique")
    expected = {**hb, "ColorLinks":[r for r in hb["ColorLinks"]
                                   if (r.get("MaterialId"),r.get("ColorId")) != (mids[0],cids[0])]}
    if len(hb["ColorLinks"])-len(expected["ColorLinks"]) != 1 or _serialize(db) != _serialize(expected):
        raise ValueError("negative fixture did not remove exactly the intended link")
    return {key:"sha256:" + hashlib.sha256(_serialize(obj)).hexdigest()
            for key,obj in (("healthy",hb),("drift",db))}
