"""Only the known, whole editorial caption; never use substring deletion."""
import copy
import re

PATTERN = re.compile(r"Diadaptasi dari halaman [0-9]+ PDF sumber Rev\. 05; disajikan kembali untuk melengkapi draf Rev\. 06\.", re.IGNORECASE)

def clean_editorial(data):
    result = copy.deepcopy(data)
    changes = []
    for position, key in enumerate(result["catalog"], 1):
        if key == 7:
            note = result["native_note"]
            if PATTERN.fullmatch(" ".join(note.split())):
                result["native_note"] = ""
                changes.append((position, "", note))
            continue
        item = result["items"][key-1] if 1 <= key <= 6 else next(x for x in result["extra_items"] if x["number"] == key)
        # PDF content is not editable by this action; only its structured caption.
        for index, section in enumerate(item["sections"]):
            note = section["note"]
            if PATTERN.fullmatch(" ".join(note.split())):
                section["note"] = ""
                changes.append((position, chr(65+index) if len(item["sections"]) > 1 else "", note))
    return result, changes
