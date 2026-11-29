import json


def jsonable(obj):
    """JSON'un bilmediği tipleri (Decimal, datetime) yazıya çevirir."""
    return json.loads(json.dumps(obj, default=str))