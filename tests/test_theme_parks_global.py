import unittest
from unittest.mock import Mock, patch

import requests

import theme_parks


class GlobalParkHoursTests(unittest.TestCase):
    def setUp(self):
        theme_parks._list_cache.update(expires=0, parks=[])
        theme_parks._schedule_cache.clear()

    def test_non_disney_park_can_be_found_and_queried(self):
        destinations = Mock()
        destinations.json.return_value = {"destinations": [{"parks": [
            {"id": "universal-id", "name": "Universal Studios Japan"}
        ]}]}
        schedule = Mock()
        schedule.json.return_value = {"schedule": [{
            "date": "2027-02-05", "type": "OPERATING",
            "openingTime": "2027-02-05T09:00:00+09:00",
            "closingTime": "2027-02-05T21:00:00+09:00",
        }]}
        with patch.object(theme_parks.requests, "get", side_effect=[destinations, schedule]):
            parks = theme_parks.get_all_parks()
            self.assertIn({"id": "universal-id", "name": "日本環球影城（Universal Studios Japan）"}, parks)
            hours = theme_parks.get_park_hours("universal-id", "2027-02-05")

        self.assertEqual(hours["opening_time"], "09:00")
        self.assertEqual(hours["closing_time"], "21:00")

    def test_park_list_still_shows_disney_when_api_fails(self):
        with patch.object(theme_parks.requests, "get", side_effect=requests.RequestException):
            parks = theme_parks.get_all_parks()
        self.assertEqual(parks, theme_parks.get_disney_parks())


if __name__ == "__main__":
    unittest.main()
