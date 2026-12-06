"""Pinned TrafficForge hard-v1 routines from scripts/hard_real.py."""

import math

def distance(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    u = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742000 * math.asin(math.sqrt(u))
