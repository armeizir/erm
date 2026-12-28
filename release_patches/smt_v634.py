from pathlib import Path
import sys

p = Path(sys.argv[1] if len(sys.argv) > 1 else "smt/admin.py")
s = p.read_text()

old = '"lihat_pdf", "pi_alignment_link")'
new = '"lihat_pdf")'

assert s.count(old) == 1, "Konfigurasi kolom berbeda"

s = s.replace(old, new, 1)
compile(s, str(p), "exec")
p.write_text(s)

print("SMT V6.3.4 PATCH: PASS")
