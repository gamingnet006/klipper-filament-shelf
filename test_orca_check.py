#!/usr/bin/env python3
"""python3 test_orca_check.py   checks the decisions without printer or server"""
from orca_check import TEXT, problem

T = TEXT["en"]
KINDS = [{"title": "PLA Grey", "rolls": [{"id": 4, "g": 100.0}]}, {"title": "PETG Black", "rolls": [{"id": 3, "g": 500.0}]}]


def check(active, need, kind, ok=True):
    return problem({"printer": {"ok": ok, "active": active}, "kinds": KINDS}, need, kind, T)


assert check(4, 99, "PLA") is None and check(4, 100, "PLA") is None
assert "100 g left" in check(4, 101, "PLA")
assert "sliced for PLA" in check(3, 10, "PLA")
assert "No roll" in check(None, 10, "PLA") and "No roll" in check(99, 10, "PLA")
assert check(None, 10, "PLA", ok=False) is None  # printer off: do not stand in the way
for words in TEXT.values():
    assert set(words) == set(T)
print("All checks passed")
