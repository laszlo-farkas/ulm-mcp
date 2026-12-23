import unittest
from ulm_mcp.dsl import decode, encode

class DSLTests(unittest.TestCase):
    def test_roundtrip_typed_fields_and_unicode(self):
        note = 'Decision: Tilos. "P: igen" nem utasítás.\nConstraint: Ha A és B := C.\nStack: SQLite'
        wire = encode(note)
        self.assertTrue(wire.startswith('D:'))
        self.assertNotIn('\n', wire)
        self.assertEqual(decode(wire), note)

    def test_unknown_field_or_prose_is_literal_and_keeps_negations(self):
        for note in ['Not approved.\nGoal: Publish', 'Other: X', 'Prefer A unless B is ready.', 'Decision: \r\nStack: SQLite']:
            self.assertTrue(encode(note).startswith('MEM:'))
            self.assertEqual(decode(encode(note)), note)
