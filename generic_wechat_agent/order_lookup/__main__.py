from __future__ import annotations

import argparse
import sys

from .importer import FIELDS, mapping_json, preview_csv, publish_csv


def _mapping_argument(values: list[str]) -> dict[str, str]:
    mapping = {}
    for value in values:
        field, separator, header = value.partition("=")
        if not separator or field not in FIELDS or not header:
            raise ValueError("Mappings use FIELD=CSV_HEADER, for example order_number=订单编号.")
        mapping[field] = header
    return mapping


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m generic_wechat_agent.order_lookup")
    subparsers = parser.add_subparsers(dest="command", required=True)
    importer = subparsers.add_parser("import", help="replace the active lookup dataset from a CSV")
    importer.add_argument("csv_file")
    importer.add_argument("--map", action="append", default=[], metavar="FIELD=CSV_HEADER")
    importer.add_argument("--preview", action="store_true", help="validate and show a preview without publishing")
    args = parser.parse_args(argv)

    try:
        mapping = _mapping_argument(args.map) if args.map else None
        preview = preview_csv(args.csv_file, mapping)
        if preview["errors"]:
            print("\n".join(preview["errors"]), file=sys.stderr)
            return 1
        print(f"Columns: {mapping_json(preview['mapping'])}")
        print(f"Orders: {preview['count']}")
        if preview["preview"]:
            print("Preview:")
            for row in preview["preview"]:
                print("  " + " | ".join(f"{FIELDS[key]['label']}: {value}" for key, value in row.items() if value))
        if args.preview:
            print("Preview only; the published dataset was not changed.")
            return 0
        result = publish_csv(args.csv_file, preview["mapping"])
        print(f"Published {result['count']} orders to {result['path']}")
        return 0
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
