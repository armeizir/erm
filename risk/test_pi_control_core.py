from itertools import product
from unittest import TestCase
from decimal import Decimal
from .pi_control_core import calculate

class PIControlCalculationTests(TestCase):
    def test_all_27_combinations(self):
        expected={3:("Sangat Efektif","0.10"),4:("Efektif","0.25"),5:("Sebagian Efektif","0.50"),6:("Kurang Efektif","0.75")}
        for a,b,c in product(("yes","partial","no"),repeat=3):
            scores,total,rating,factor=calculate(a,b,c)
            want=({"yes":1,"partial":3,"no":6}[a],{"yes":1,"partial":2,"no":3}[b],{"yes":1,"partial":2,"no":3}[c])
            self.assertEqual(scores,want);self.assertEqual(total,sum(want))
            label,f=expected.get(total,("Tidak Efektif","1.00"))
            self.assertEqual((rating,factor),(label,Decimal(f)))
    def test_invalid_answers(self):
        for a in ("",None,1,"YES"):
            with self.assertRaises(ValueError):calculate(a,"yes","yes")
    def test_document_example(self):
        self.assertEqual(calculate("yes","partial","partial")[1:],(5,"Sebagian Efektif",Decimal("0.50")))
