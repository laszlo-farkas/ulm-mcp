"""A small reversible notation for typed notes; arbitrary prose stays verbatim."""
import json
import re

FIELDS = {"Entity": "E", "Goal": "G", "Decision": "D", "Constraint": "C",
          "Preference": "P", "Stack": "S", "Context": "X"}
EXPAND = {short: name for name, short in FIELDS.items()}
LEGEND = "DSL v1: E Entity, G Goal, D Decision, C Constraint, P Preference, S Stack, X Context. MEM is literal source text."


def encode(text: str) -> str:
    quoted = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    full = "MEM:" + quoted(text)
    records = []
    for line in text.split("\n"):
        field, sep, value = line.partition(": ")
        if not sep or field not in FIELDS or not value.strip() or "\r" in value:
            return full
        records.append(f"{FIELDS[field]}:{quoted(value)}")
    compact = " ".join(records)
    return compact if len(compact.encode()) < len(full.encode()) else full


def decode(text: str) -> str:
    if text.startswith("MEM:"):
        value = json.loads(text[4:])
        if not isinstance(value, str):
            raise ValueError("Invalid literal")
        return value
    reader = json.JSONDecoder()
    records = []
    while text:
        match = re.match(r"^([EGDCPSX]):", text)
        if not match:
            raise ValueError("Invalid field")
        value, end = reader.raw_decode(text[2:])
        if not isinstance(value, str):
            raise ValueError("Invalid value")
        records.append(f"{EXPAND[match[1]]}: {value}")
        rest = text[2+end:]
        if rest and not rest.startswith(" "):
            raise ValueError("Invalid separator")
        text = rest[1:]
    return "\n".join(records)
