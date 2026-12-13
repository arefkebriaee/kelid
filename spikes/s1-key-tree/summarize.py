"""Print a markdown digest of results/*.json (used to fill the README tables)."""
import glob, json, os
rows = []
for f in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "results", "*.json"))):
    d = json.load(open(f)); a = d["args"]; name = os.path.basename(f)[:-5]
    ing = d.get("ingest", {}); ex = d.get("expand", {}); sc = d.get("scroll", [])
    mx = max((s["cost_ms_max"] for s in sc), default=None)
    bulk = ex.get("bulk_100k", {}).get("expand_ms"); sess = ex.get("session_big", {}).get("expand_ms")
    r = d.get("refresh", {})
    rows.append((name, d["platform"], a["view"], a["backend"], a["layout"], a["n"], a["source"],
                 ing.get("seconds"), ing.get("keys_per_s"), ing.get("max_block_ms"), d.get("rss_growth_mb"),
                 mx, bulk and round(sum(bulk) / len(bulk), 1), sess and round(max(sess), 1),
                 r.get("swap_restore_ms"), r.get("rescan_max_block_ms"), r.get("peak_rss_during_rescan_mb")))
hdr = ("run", "platform", "view", "backend", "layout", "n", "source", "ingest s", "keys/s", "max block ms", "RSS growth MB",
       "worst frame ms", "expand 100k ms", "expand big ms", "refresh restore ms", "refresh max block", "refresh peak RSS")
print("| " + " | ".join(hdr) + " |"); print("|" + "---|" * len(hdr))
for r in rows:
    print("| " + " | ".join("" if x is None else str(x) for x in r) + " |")
