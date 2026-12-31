import unittest

from scripts.verify_extraction import reconcile


def listing(speaker="Oza", names=("A", "B", "C"), timestamp=30):
    return {
        "compilation_type": "top_3", "speaker": speaker, "topic": "Film",
        "items": [{"name": name, "rank": i + 1, "timestamp_s": timestamp + i}
                  for i, name in enumerate(names)],
    }


class AgreementTests(unittest.TestCase):
    def test_confirmed_list(self):
        roster = [{"name": "Oza"}]
        result = reconcile("podcast", roster, [listing()], "podcast", roster, [listing(timestamp=40)])
        self.assertEqual(result[0], "podcast")
        self.assertEqual(len(result[2]), 1)
        self.assertFalse(result[3])

    def test_disputed_speaker_is_not_published(self):
        result = reconcile("podcast", [{"name": "Oza"}], [listing()],
                           "podcast", [{"name": "Kemal"}], [listing(speaker="Kemal")])
        self.assertEqual(result[1:3], ([], []))
        self.assertTrue(result[3])

    def test_disputed_items_are_not_published(self):
        roster = [{"name": "Oza"}]
        result = reconcile("podcast", roster, [listing()], "podcast", roster,
                           [listing(names=("A", "B", "D"))])
        self.assertEqual(result[2], [])
        self.assertTrue(result[3])

    def test_other_and_disputed_classification(self):
        roster = [{"name": "Oza"}]
        self.assertEqual(reconcile("other", roster, [listing()], "other", roster, [listing()])[2], [])
        self.assertEqual(reconcile("podcast", roster, [], "other", roster, [])[0], "uncertain")

    def test_missing_list_triggers_retry(self):
        roster = [{"name": "Oza"}]
        self.assertTrue(reconcile("podcast", roster, [], "podcast", roster, [listing()])[3])


if __name__ == "__main__":
    unittest.main()
