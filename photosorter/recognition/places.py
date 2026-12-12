import gzip
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"


def coordinates(exif):
    try:
        gps = exif.get_ifd(34853)
        result = []
        for tag, directions, limit in [(2, "NS", 90), (4, "EW", 180)]:
            degrees, minutes, seconds = map(float, gps[tag])
            value = degrees + minutes / 60 + seconds / 3600
            sign = directions.index(gps[tag - 1])
            if not (0 <= value <= limit and 0 <= minutes < 60 and 0 <= seconds < 60):
                return None
            result.append(value if sign == 0 else -value)
        return result
    except (KeyError, TypeError, ValueError, ArithmeticError, OSError, SyntaxError):
        return None


UNKNOWN_PLACE = "Место не определено"



class Places:
    def __init__(self):
        import shapely

        self.names = []
        polygons = []
        with gzip.open(DATA / "countries_ru.json.gz", "rt", encoding="utf8") as file:
            for country, encoded in json.load(file):
                geometry = shapely.from_wkb(bytes.fromhex(encoded))
                for polygon in shapely.get_parts(geometry):
                    polygons.append(polygon)
                    self.names.append(country)
        self.borders = shapely.STRtree(polygons)
        self.tree = None

    @staticmethod
    def xyz(points):
        import numpy as np

        lat, lon = np.radians(points).T
        return np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))

    def russian_settlement(self, position):
        if self.tree is None:
            from scipy.spatial import cKDTree

            with gzip.open(DATA / "settlements_ru.json.gz", "rt", encoding="utf8") as file:
                rows = json.load(file)
            self.settlements = [name for _, _, name in rows]
            points = self.xyz([(lat, lon) for lat, lon, _ in rows])
            self.tree = cKDTree(points)
            self.metro_centres = {name: points[i] for i, name in enumerate(self.settlements)
                                  if name in ("Москва", "Санкт-Петербург")}
        point = self.xyz([position])[0]
        for name, centre in self.metro_centres.items():
            if sum((point - centre) ** 2) <= (50 / 6371) ** 2:
                return name
        distance, index = self.tree.query(point)
        if distance * 6371 <= 100:
            return self.settlements[index]
        return UNKNOWN_PLACE

    def folders(self, position):
        from shapely import Point

        if position is None:
            return [UNKNOWN_PLACE]
        lat, lon = position
        point = Point(lon, lat)
        matches = self.borders.query(point, predicate="intersects")
        if not len(matches):
            matches = self.borders.query_nearest(point, max_distance=0.01)
        if not len(matches):
            return [UNKNOWN_PLACE]
        country = self.names[matches[0]]
        if country == "Россия":
            return [country, self.russian_settlement(position)]
        return [country]
