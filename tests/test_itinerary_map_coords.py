"""行程地圖：沒連到網站資料的項目用名稱比對同城市的景點／餐廳／住宿，借用座標讓路線能連起來。"""
import unittest
from unittest.mock import MagicMock

from blueprints.member import _match_map_coords


def catalog_cursor():
    cursor = MagicMock()
    cursor.fetchall.side_effect = [
        [{"name": "大湖公園水榭歌臺", "latitude": 25.08, "longitude": 121.60},
         {"name": "臺北101", "latitude": 25.03, "longitude": 121.56}],
        [{"name": "六品小館 內湖店", "latitude": 25.07, "longitude": 121.58}],
        [],
    ]
    return cursor


class MapCoordsTests(unittest.TestCase):
    def test_unlinked_items_borrow_coordinates_by_name(self):
        items = [
            {"item_type": "attraction", "title": "大湖公園水榭歌臺", "map_lat": None, "map_lng": None},
            {"item_type": "attraction", "title": "台北 101", "map_lat": None, "map_lng": None},       # 臺/台、空白不同也算同一個
            {"item_type": "restaurant", "title": "六品小館內湖店", "map_lat": None, "map_lng": None},
            {"item_type": "attraction", "title": "完全不認識的地方", "map_lat": None, "map_lng": None},
            {"item_type": "transport", "title": "大湖公園水榭歌臺", "map_lat": None, "map_lng": None},  # 交通項目不比對
        ]
        _match_map_coords(catalog_cursor(), items, 3)
        self.assertEqual([(i["map_lat"], i["map_lng"]) for i in items],
                         [(25.08, 121.60), (25.03, 121.56), (25.07, 121.58), (None, None), (None, None)])

    def test_specific_address_is_left_for_google_lookup(self):
        items = [
            {"item_type": "restaurant", "title": "君曜雞湯", "address": "110台北市信義區信義路四段393號", "map_lat": None, "map_lng": None},
            {"item_type": "accommodation", "title": "台北市區飯店", "address": "台北市", "map_lat": None, "map_lng": None},  # 地址太籠統
            {"item_type": "restaurant", "title": "某餐廳", "address": "https://maps.app.goo.gl/x1", "map_lat": None, "map_lng": None},
            {"item_type": "attraction", "title": "大湖公園水榭歌臺", "address": "內湖區成功路五段31號", "map_lat": None, "map_lng": None},
        ]
        _match_map_coords(catalog_cursor(), items, 3)
        self.assertEqual(items[0].get("map_find"), "君曜雞湯 110台北市信義區信義路四段393號")
        self.assertIsNone(items[1].get("map_find"))
        self.assertIsNone(items[2].get("map_find"))
        self.assertIsNone(items[3].get("map_find"))  # 網站資料已經對到位置，不需要再查
        self.assertEqual(items[3]["map_lat"], 25.08)

    def test_place_without_address_is_looked_up_with_city(self):
        items = [
            {"item_type": "attraction", "title": "陽明山", "address": None, "map_lat": None, "map_lng": None},
            {"item_type": "amusement_park", "title": "兒童新樂園", "address": "", "map_lat": None, "map_lng": None},
            {"item_type": "attraction", "title": "信義商圈", "address": "台北市信義區", "map_lat": None, "map_lng": None},
            {"item_type": "accommodation", "title": "台北市區飯店", "address": None, "map_lat": None, "map_lng": None},
            {"item_type": "transport", "title": "陽明山", "address": None, "map_lat": None, "map_lng": None},
        ]
        _match_map_coords(catalog_cursor(), items, 3, "台北市")
        self.assertEqual([i.get("map_find") for i in items],
                         ["陽明山 台北市", "兒童新樂園 台北市", "信義商圈 台北市信義區", None, None])

    def test_items_with_coordinates_are_left_alone_and_no_query_needed(self):
        cursor = MagicMock()
        items = [{"item_type": "attraction", "title": "台北101", "map_lat": 1, "map_lng": 2}]
        _match_map_coords(cursor, items, 3)
        self.assertEqual((items[0]["map_lat"], items[0]["map_lng"]), (1, 2))
        cursor.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
