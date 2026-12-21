"""PI-bright-CORP-MRK-02 Rev.06 draft, Appendix 2. Pure calculation."""
from decimal import Decimal

METHOD = "PI-bright-CORP-MRK-02 Rev.06 (Draft) / Lampiran 2"
QUESTIONS = (
    "Apakah kontrol dapat langsung menangani penyebab/dampak risiko?",
    "Apakah kontrol resmi telah didokumentasikan dan dikomunikasikan?",
    "Apakah kontrol telah diterapkan dalam kegiatan secara konsisten?",
)
ANSWERS = (("yes","Ya"),("partial","Sebagian"),("no","Tidak"))
MAPPING = ({"yes":1,"partial":3,"no":6},{"yes":1,"partial":2,"no":3},{"yes":1,"partial":2,"no":3})
RATINGS = {3:("Sangat Efektif","0.10"),4:("Efektif","0.25"),5:("Sebagian Efektif","0.50"),6:("Kurang Efektif","0.75")}

def calculate(a,b,c):
    try:
        scores=tuple(m[v] for m,v in zip(MAPPING,(a,b,c)))
    except (KeyError,TypeError):
        raise ValueError("Ketiga jawaban wajib valid.") from None
    total=sum(scores)
    label,factor=RATINGS.get(total,("Tidak Efektif","1.00"))
    return scores,total,label,Decimal(factor)
