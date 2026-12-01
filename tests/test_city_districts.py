import unittest

from utils import extract_district


class CityDistrictTests(unittest.TestCase):
    def test_taipei_name_variants_resolve_the_same_district(self):
        self.assertEqual(extract_district("臺北市中山區南京東路", "台北市"), "中山區")
        self.assertEqual(extract_district("台北市中山區南京東路", "臺北市"), "中山區")

    def test_unrelated_place_name_is_not_treated_as_a_district(self):
        self.assertIsNone(extract_district("台北市內湖科技園區", "台北市"))


if __name__ == "__main__":
    unittest.main()
