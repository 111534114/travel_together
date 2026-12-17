import unittest
from unittest.mock import Mock, patch

import requests
from flask import Flask

import nearby_osm
from blueprints.member import member_bp


class NearbyOsmTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(member_bp)
        self.client = app.test_client()
        nearby_osm._cache.clear()
        self.addCleanup(nearby_osm._cache.clear)

    def search(self, radius=500):
        return self.client.post("/member/attractions/nearby",
                                json=dict(lat=25.04722, lon=121.51723, radius=radius))

    @patch("nearby_osm.requests.get")
    def test_retry_and_cache(self, post):
        response = Mock(status_code=200)
        response.json.return_value = {"elements": [
            dict(type="way", id=1, center=dict(lat=25, lon=121), tags={"name": "Park"})]}
        post.side_effect = [requests.Timeout(), response]
        self.assertEqual(self.search(3000).json["elements"][0]["lat"], 25)
        self.assertEqual(self.search().status_code, 200)
        self.assertEqual(post.call_count, 2)
        self.assertNotEqual(post.call_args_list[0].args, post.call_args_list[1].args)

    @patch("nearby_osm.requests.get")
    def test_invalid_and_empty(self, post):
        self.assertEqual(self.search(50000).status_code, 400)
        post.assert_not_called()
        post.return_value.status_code = 200
        post.return_value.json.side_effect = [ValueError(), requests.Timeout(), {"elements": []}]
        self.assertEqual(self.search().json["error"], "timeout")
        self.assertEqual(self.search().json, {"elements": []})
