"""The size opinions and statutes are read at, kept between windows."""

import unittest
from unittest import mock

import reader_font


class SizeTests(unittest.TestCase):
    def setUp(self):
        self.config = {}
        for name, new in (("load_config", lambda: dict(self.config)),
                          ("save_config", self.config.update),
                          ("_size", 11)):
            patcher = mock.patch.object(reader_font, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_step_is_what_the_next_window_opens_at(self):
        self.assertEqual(reader_font.step(11, 2), 13)
        self.assertEqual(reader_font.size(), 13)
        self.assertEqual(self.config, {"opinion_font_pt": 13})

    def test_nought_goes_back_to_the_usual_size(self):
        self.assertEqual(reader_font.step(20, 0), reader_font.USUAL)

    def test_it_stops_at_the_smallest_and_the_largest(self):
        self.assertEqual(reader_font.step(24, 1), 24)
        self.assertEqual(reader_font.step(7, -1), 7)
        self.assertEqual(self.config, {})       # nothing changed

    def test_a_size_that_makes_no_sense_is_the_usual_one(self):
        self.assertEqual(reader_font._allowed("large"), reader_font.USUAL)
        self.assertEqual(reader_font._allowed(99), reader_font.LARGEST)


if __name__ == "__main__":
    unittest.main()
