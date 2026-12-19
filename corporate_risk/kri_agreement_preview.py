"""Read-only preview of an unsigned BA from its frozen agreement snapshot."""
import hashlib
import json
from io import BytesIO

def digest(value):
    return hashlib.sha256(value).hexdigest()

def printable_word(a, signed, generator=None):
    from docx import Document
    word=bytes(a.document)
    if digest(word)!=a.document_sha256:
        raise ValueError("Checksum Word tidak cocok")
    if signed:
        return word
    d=Document(BytesIO(word))
    # Already inline: use the exact archived bytes.
    if len(d.tables)==2 and len(d.tables[0].columns)==11:
        return word
    if len(d.tables)!=2 or len(d.tables[1].columns)!=9:
        raise ValueError("Format arsip BA tidak dikenal")
    raw=json.dumps(a.snapshot,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str).encode()
    if digest(raw)!=a.snapshot_sha256:
        raise ValueError("Checksum snapshot tidak cocok")
    if generator is None:
        from .kri_agreement_doc import generate
        generator=generate
    return generator(a.snapshot)
