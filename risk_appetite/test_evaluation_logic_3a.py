from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from .evaluation_logic import compare_boundary, summarize, KINDS


def bound(kind='Limit', operator='<=', direction='Naik', value=10):
    return SimpleNamespace(kind=kind, operator=operator, direction=direction, value=value)


class EvaluationLogicTests(TestCase):
    def test_all_operators_and_endpoints(self):
        for op, direction, observed, expected in [('<','Naik',10,'BREACH'), ('<=','Naik',10,'WITHIN'),
                ('>','Turun',10,'BREACH'), ('>=','Turun',10,'WITHIN'), ('=','Naik',10,'WITHIN'),
                ('=','Turun',11,'BREACH')]:
            with self.subTest(op=op, observed=observed):
                self.assertEqual(compare_boundary(bound(operator=op,direction=direction),observed)['status'],expected)

    def test_warning_and_signed_margin_both_directions(self):
        r = compare_boundary(bound(kind='Appetite'), 12)
        self.assertEqual((r['status'], r['margin']), ('WARNING', Decimal('-2')))
        r = compare_boundary(bound(operator='>=',direction='Turun'), 12)
        self.assertEqual((r['status'], r['margin']), ('WITHIN', Decimal('2')))
        r = compare_boundary(bound(operator='=',direction='Turun'), 8)
        self.assertEqual(r['margin'], Decimal('-2'))

    def test_zero_is_not_missing(self):
        self.assertEqual(compare_boundary(bound(value=0),0)['observed'],Decimal('0'))
        for v in (None, '', 'NaN', 'Infinity', True, '7 jam'):
            with self.subTest(value=v):
                self.assertEqual(compare_boundary(bound(),v)['status'],'NO DATA')

    def test_invalid_boundary_fail_closed(self):
        for b in (bound(operator='>='),bound(operator='<',direction='Turun'),bound(operator='?'),bound(value='NaN'),bound(kind='Other')):
            self.assertEqual(compare_boundary(b,12)['status'],'INVALID')

    def test_group_summary_requires_four_unique_boundaries(self):
        rows = [{'kind':kind,'status':'WITHIN'} for kind in KINDS]
        self.assertEqual(summarize(rows)['status'],'NORMAL')
        self.assertFalse(summarize(rows[:-1])['complete'])
        self.assertEqual(summarize(rows[:-1])['status'],'NO DATA')
        self.assertEqual(summarize(rows+[rows[0]])['status'],'NO DATA')
        self.assertEqual(summarize([])['status'],'NO DATA')

    def test_group_precedence_and_incomplete_breach(self):
        rows = [{'kind':kind,'status':'WARNING' if kind=='Appetite' else 'WITHIN'} for kind in KINDS]
        self.assertEqual(summarize(rows)['status'],'WARNING')
        rows[1]['status']='BREACH'
        self.assertEqual(summarize(rows)['status'],'BREACH')
        rows[-1]['status']='NO DATA'
        self.assertEqual(summarize(rows)['status'],'BREACH')
        self.assertFalse(summarize(rows)['complete'])
        rows[1]['status']='WITHIN'
        self.assertEqual(summarize(rows)['status'],'NO DATA')
