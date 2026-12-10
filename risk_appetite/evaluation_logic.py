"""Read-only RAF 3A comparison rules. No Django, no threshold inference."""
from decimal import Decimal, InvalidOperation
from operator import lt, le, eq, ge, gt
from collections import Counter

KINDS = ('Appetite', 'Tolerance', 'Limit', 'Capacity')
OPS = {'<': lt, '<=': le, '=': eq, '>=': ge, '>': gt}


def decimal_value(value):
    if value is None or isinstance(value, bool):
        raise ValueError('Angka kosong / tidak valid')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError('Angka tidak valid') from exc
    if not number.is_finite():
        raise ValueError('Angka tidak finite')
    return number


def compare_boundary(boundary, observed):
    """Operator defines the ACCEPTABLE condition, including strict endpoints."""
    kind, op, direction = boundary.kind, boundary.operator, boundary.direction
    if (kind not in KINDS or op not in OPS or direction not in ('Naik', 'Turun')
            or (direction == 'Naik' and op in ('>', '>='))
            or (direction == 'Turun' and op in ('<', '<='))):
        return {'status': 'INVALID', 'reason': 'Operator / arah / jenis batas tidak konsisten'}
    try:
        limit = decimal_value(boundary.value)
    except ValueError as exc:
        return {'status': 'INVALID', 'reason': str(exc)}
    try:
        actual = decimal_value(observed)
    except ValueError as exc:
        return {'status': 'NO DATA', 'reason': str(exc)}
    accepted = OPS[op](actual, limit)
    margin = -abs(actual-limit) if op == '=' else (limit-actual if direction == 'Naik' else actual-limit)
    status = 'WITHIN' if accepted else ('WARNING' if kind == 'Appetite' else 'BREACH')
    return {'status': status, 'observed': actual, 'margin': margin,
            'reason': 'Memenuhi operator batas' if accepted else 'Tidak memenuhi operator batas'}


def summarize(rows):
    """Four unique kinds per source required. No averaging or cross-source merging."""
    counts = Counter(row['kind'] for row in rows)
    missing = [kind for kind in KINDS if not counts[kind]]
    duplicate = [kind for kind, count in counts.items() if count > 1]
    valid = not missing and not duplicate and not (counts.keys() - set(KINDS))
    statuses = {row['status'] for row in rows}
    complete = valid and statuses <= {'WITHIN', 'WARNING', 'BREACH'}
    # A known hard breach stays visible even with missing data, but is not complete.
    if 'BREACH' in statuses:
        status = 'BREACH'
    elif not complete:
        status = 'NO DATA'
    elif 'WARNING' in statuses:
        status = 'WARNING'
    else:
        status = 'NORMAL'
    return {'status': status, 'complete': complete, 'missing': missing, 'duplicate': duplicate}
