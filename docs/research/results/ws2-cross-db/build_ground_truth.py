import json
import sys


def parse_pg_array(s: str) -> list[str]:
    return s.strip("{}").split(",")


def main(dump_path: str, out_path: str) -> None:
    rels = []
    with open(dump_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            cs, ct, cc, ps, pt, pc = line.split("|")
            child = f"{cs}.{ct}"
            parent = f"{ps}.{pt}"
            child_cols = ",".join(parse_pg_array(cc))
            parent_cols = ",".join(parse_pg_array(pc))
            rels.append(f"{child}({child_cols})->{parent}({parent_cols})")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"relationship": sorted(set(rels))}, f, indent=2)
        f.write("\n")
    print(f"wrote {len(set(rels))} relationships to {out_path}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
