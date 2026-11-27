"""CI check: a replayed run must reproduce the published report's scores exactly.

Usage: python tests/check_replay.py <replayed.json> <published.json>
"""
import json
import sys


def scores(path):
    with open(path, "r", encoding="utf-8") as fh:
        report = json.load(fh)
    s = report["summary"]
    per_case = {c["id"]: (c["tp"], c["fp"], c["fn"], c["status"]) for c in report["cases"]}
    return (s["overall"]["tp"], s["overall"]["fp"], s["overall"]["fn"]), per_case, s.get("without_verify")


def main():
    got, want = scores(sys.argv[1]), scores(sys.argv[2])
    if got != want:
        diff = sorted(k for k in set(got[1]) | set(want[1]) if got[1].get(k) != want[1].get(k))
        print("replay does not match the published report. Overall %s vs %s. Differing cases: %s" % (got[0], want[0], diff))
        return 1
    print("replay matches the published report: tp/fp/fn = %s over %d cases" % (got[0], len(got[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
