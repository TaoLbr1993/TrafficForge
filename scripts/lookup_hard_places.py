"""Look up one or more named options in a hard-set public OSM index."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--place", action="append", required=True, help="Exact public place name; repeat for several")
    args = parser.parse_args()
    wanted = set(args.place)
    with args.catalog.open(encoding="utf8") as f:
        matches = [row for line in f if (row := json.loads(line))["place"] in wanted]
    missing = wanted - {r["place"] for r in matches}
    if missing:
        parser.error("Unknown place names: " + ", ".join(sorted(missing)))
    print(json.dumps(matches, ensure_ascii=False))


if __name__ == "__main__":
    main()
