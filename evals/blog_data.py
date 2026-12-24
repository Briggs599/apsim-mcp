"""Print season-by-season yields from real APSIM for the blog post's figures, as JSON."""
import asyncio
import json
import tempfile
from pathlib import Path

from apsim_evals.cases.common import SOW, by_level, rate
from apsim_evals.client import connect


async def main():
    async with connect("apsim", Path(tempfile.mkdtemp())) as t:
        out = {}
        levels = list(range(0, 201, 20))
        for name, years in (("n_1981_1995", (1981, 1995)), ("n_1976_1995", (1976, 1995))):
            res = await by_level(t, await t.open("Wheat", years), [rate(*levels)])
            out[name] = {int(k[0]): {int(y): round(v, 1) for y, v in ys.items()} for k, ys in res.items()}
        res = await by_level(t, await t.open("Wheat", (1961, 1990)), [
            {"name": "MinRain", "path": f"[{SOW}].Script.MinRain", "values": [10, 25, 50]}])
        out["trigger"] = {int(k[0]): {int(y): round(v, 1) for y, v in ys.items()} for k, ys in res.items()}
        for key, val in out.items():
            for lvl, ys in val.items():
                print("DATA", json.dumps([key, lvl, ys]))


asyncio.run(main())
