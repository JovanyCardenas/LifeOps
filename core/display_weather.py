from http.client import HTTPSConnection, HTTPException
import json
from math import isfinite
from urllib.parse import urlencode

from django.core.cache import cache


def conditions(code):
    if code in {0, 1}:
        return "Clear"
    if code in {2, 3}:
        return "Cloudy"
    if code in {45, 48}:
        return "Fog"
    if code >= 95:
        return "Thunderstorms"
    if code in {71, 73, 75, 77, 85, 86}:
        return "Snow"
    return "Rain or drizzle" if code >= 51 else "Conditions unavailable"


def current_weather(latitude, longitude):
    key = f"display-weather:{latitude}:{longitude}"
    cached = cache.get(key)
    if cached is not None:
        return cached or None

    connection = HTTPSConnection("api.open-meteo.com", timeout=3)
    weather = None
    try:
        query = urlencode({
            "latitude": latitude, "longitude": longitude, "temperature_unit": "fahrenheit",
            "current": "temperature_2m,weather_code",
        })
        connection.request("GET", f"/v1/forecast?{query}", headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status == 200:
            raw = json.loads(response.read(65536))["current"]
            temperature = float(raw["temperature_2m"])
            if isfinite(temperature):
                weather = {"temperature": round(temperature), "conditions": conditions(int(raw["weather_code"]))}
    except (OSError, HTTPException, KeyError, ValueError, TypeError, OverflowError):
        pass
    finally:
        connection.close()
    cache.set(key, weather or {}, 600 if weather else 60)
    return weather
