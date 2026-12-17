"""Fixed Overpass queries for the nearby attractions page."""
import logging
from math import cos, radians
from threading import BoundedSemaphore, Lock
from time import monotonic

import requests


HOSTS = ("maps.vk.com/osm/tools/overpass", "overpass.private.coffee")
_cache = {}
_lock = Lock()
_slots = BoundedSemaphore(3)
_tags = ("name", "name:zh", "name:zh-Hant", "tourism", "amenity", "leisure",
         "addr:full", "addr:city", "addr:district", "addr:street", "addr:housenumber")


def _query(lat, lon, radius):
    # Allow for rounding to 0.001 degrees. The browser checks exact distances.
    dy = (radius + 100) / 110000
    dx = dy / max(0.001, cos(radians(min(90, abs(lat) + dy))))
    if abs(lat) + dy >= 90 or abs(lon) + dx >= 180:
        area = f"(around:{radius + 100},{lat:.3f},{lon:.3f})"
    else:
        area = f"({lat-dy:.6f},{lon-dx:.6f},{lat+dy:.6f},{lon+dx:.6f})"
    return f'''[out:json][timeout:10];(
        nwr["tourism"~"^(attraction|museum|viewpoint|gallery|zoo|theme_park|aquarium)$"]["name"]{area};
        nwr["amenity"~"^(restaurant|fast_food|food_court|cafe|ice_cream)$"]["name"]{area};
        nwr["leisure"="park"]["name"]{area};
    );out center;'''


def _fetch(query):
    for host in HOSTS:
        try:
            response = requests.get(
                f"https://{host}/api/interpreter", params={"data": query},
                headers={"User-Agent": "TravelTogether/1.0 (nearby attractions)"},
                timeout=(3, 18 if host == HOSTS[0] else 8),
            )
            if response.status_code in (429, 503):
                error = "busy"
            elif response.status_code in (408, 504):
                error = "timeout"
            else:
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict) or data.get("remark") or not isinstance(data.get("elements"), list):
                    raise ValueError
                places = []
                for item in data["elements"]:
                    point = item.get("center", item)
                    tags = item["tags"]
                    places.append(dict(type=item["type"], id=item["id"], lat=point["lat"],
                                       lon=point["lon"], tags={k: tags[k] for k in _tags if k in tags}))
                return places, None
        except requests.Timeout:
            error = "timeout"
        except (ValueError, KeyError, TypeError, AttributeError):
            error = "invalid_response"
        except requests.RequestException:
            error = "connection"
        logging.getLogger(__name__).warning("Overpass %s: %s", host, error)
    return [], error


def search_osm(lat, lon, radius):
    key = (lat, lon, radius)
    with _lock:
        now = monotonic()
        for old in list(_cache):
            if _cache[old][0] <= now:
                del _cache[old]
        # A larger cached box covers the same centre. The UI filters by radius.
        for size in (500, 1000, 3000):
            candidate = (lat, lon, size)
            if size >= radius and candidate in _cache:
                return _cache[candidate][1], None
    if not _slots.acquire(blocking=False):
        return [], "busy"
    try:
        places, error = _fetch(_query(*key))
        if not error:
            with _lock:
                if len(_cache) >= 12:
                    del _cache[next(iter(_cache))]
                _cache[key] = (monotonic() + 300, places)
        return places, error
    finally:
        _slots.release()
