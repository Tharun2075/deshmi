"""combine/_usable and w2a: an unbound column (NUL marker) or an answer with no evidence never ships."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from packs.combine import _usable


def test_usable_needs_evidence():
    assert not _usable({"answer": "3 records", "evidence": []})
    assert not _usable({"answer": "3 records", "evidence": ["  "]})
    assert _usable({"answer": "3 records", "evidence": ["SRC_1 | f.csv | 3"]})


def test_usable_rejects_unbound_marker():
    assert not _usable({"answer": "0 records have a stored age (\0age)", "evidence": ["SRC_1 | f | x"]})
    assert not _usable({"answer": "0 records", "evidence": ["SRC_1 | properties \0age | 0"]})
