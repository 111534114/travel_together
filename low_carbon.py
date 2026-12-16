"""Conservative, illustrative comparison for active-travel itinerary legs."""

SPEED_KMH = {"步行": 4.5, "腳踏車": 15.0, "自行車": 15.0, "YouBike": 15.0}
# US EPA's typical passenger-car estimate is about 400 g CO2 per mile.
CAR_KG_CO2_PER_KM = 0.4 / 1.609344


def active_travel_summary(items):
    distance = 0.0
    legs = 0
    for item in items:
        method = str(item.get("transport_method") or "").strip()
        try:
            minutes = float(item.get("transport_minutes") or 0)
        except (TypeError, ValueError):
            continue
        if method in SPEED_KMH and 0 < minutes <= 240:
            distance += minutes * SPEED_KMH[method] / 60
            legs += 1
    if not legs:
        return None
    return {"legs": legs, "distance_km": round(distance, 1),
            "avoided_car_kg": round(distance * CAR_KG_CO2_PER_KM, 1)}
