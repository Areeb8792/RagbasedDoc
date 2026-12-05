import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import unittest
from rag.services.stream_parser import IncrementalJsonStreamParser

class TestStreamParser(unittest.TestCase):
    def test_incremental_parsing(self):
        parser = IncrementalJsonStreamParser()
        c1 = '{\n  "answer": "Hello '
        c2 = 'world!\nThis is a \\"test\\" '
        c3 = 'stream.",\n  "cited_sources": ["source_1"],\n  "follow_up_questions": ["Q1?"]\n}'

        d1 = parser.feed(c1)
        self.assertEqual(d1, ['Hello '])

        d2 = parser.feed(c2)
        self.assertEqual(d2, ['world!\nThis is a "test" '])

        d3 = parser.feed(c3)
        self.assertEqual(d3, ['stream.'])

        self.assertTrue(parser.answer_completed)
        self.assertEqual(parser.get_full_answer(), 'Hello world!\nThis is a "test" stream.')

if __name__ == '__main__':
    unittest.main()
