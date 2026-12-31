"""SSURGO: US soil survey profiles from USDA NRCS Soil Data Access, mapped onto APSIM.

SSURGO is the detailed soil survey of the United States (and its territories), mapped
at 1:12,000 to 1:63,360. Each map unit holds one or more named components (soil series)
with measured or estimated horizon data: bulk density, water at 1/3 and 15 bar, saturated
water, Ksat, organic matter, texture, pH, CEC and EC, often to 2 m. That is much closer to
a paddock than SoilGrids' 250 m global grid, which stops at 1 m.

This module asks Soil Data Access (SDA) which map unit lies under a point, takes its
dominant component (or one you name) and turns its horizons into an APSIM soil in the
shape ``apsoil.map_soil`` returns, so ``engine.set_soil_apsoil`` can write it:

* Horizons are averaged by thickness onto standard layers (150, 150, 300, 300 ... mm),
  down to the deepest horizon with data, at most 2 m.
* DUL = water at 1/3 bar, LL15 = water at 15 bar, SAT = saturated water, BD = bulk
  density at 1/3 bar, KS = Ksat (um/s x 86.4 = mm/day), Carbon = organic matter / 1.724.
  Where SSURGO leaves a horizon's water value or BD blank, the Saxton & Rawls (2006)
  equations fill it from that horizon's sand, clay and organic matter, and the metadata of
  each layer it touches says so.
* SAT is kept within what BD allows, and DUL and LL15 below SAT, as APSIM checks.
* SSURGO has no crop lower limits, so every crop gets LL = LL15, KL = 0.06 and XF = 1,
  as with SoilGrids. Organic pools (FBiom, FInert, FOM) use generic values for
  cropped soils.

No key or sign-up. Data use: SSURGO is public domain (US Government work); credit USDA
NRCS (see ``ATTRIBUTION``).
Docs: https://sdmdataaccess.sc.egov.usda.gov/WebServiceHelp.aspx and
https://www.nrcs.usda.gov/resources/data-and-reports/soil-survey-geographic-database-ssurgo
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Optional

from . import apsoil

SDA_URL = "https://SDMDataAccess.sc.egov.usda.gov/Tabular/post.rest"
ATTRIBUTION = ("Soil data: Soil Survey Staff, Natural Resources Conservation Service, USDA. "
               "Soil Survey Geographic (SSURGO) Database, via Soil Data Access, public domain")
NAN = float("nan")
STANDARD_LAYERS_MM = (150, 150, 300, 300, 300, 300, 300, 200)
MAX_DEPTH_MM = 2000
MIN_LAST_LAYER_MM = 50
SOIL_CN = 12.0
ROOT_WT = 500.0
ROOT_CN = 40.0
SWCON = 0.3
MIN_LL15 = 0.005
_FBIOM = (0.04, 0.02, 0.02, 0.02, 0.01)
_FINERT = (0.4, 0.6, 0.8, 0.9, 0.95)
_USER_AGENT = "apsim-mcp (+https://github.com/Briggs599/apsim-mcp)"
_COLUMNS = ("mukey", "muname", "areasymbol", "areaname", "cokey", "compname", "comppct_r",
            "majcompflag", "taxorder", "taxsubgrp", "hydgrp", "hzname", "hzdept_r",
            "hzdepb_r", "dbthirdbar_r", "wthirdbar_r", "wfifteenbar_r", "wsatiated_r",
            "ksat_r", "om_r", "sandtotal_r", "silttotal_r", "claytotal_r", "ph1to1h2o_r",
            "cec7_r", "ec_r")
_NUMERIC = set(_COLUMNS[12:]) | {"comppct_r"}
SOURCE_TAG = "SSURGO"
PTF_TAG = "Saxton & Rawls 2006 from texture and OM"


class SsurgoError(Exception):
    """An SSURGO request or mapping failed. The message is safe to show."""


# ---------------------------------------------------------------------------
# network
# ---------------------------------------------------------------------------
def net_timeout() -> float:
    try:
        return float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45"))
    except (TypeError, ValueError):
        return 45.0


def point_query(lat: float, lon: float) -> str:
    """SQL for every component and horizon of the map unit under (lat, lon)."""
    cols = ", ".join(
        {"mukey": "mu.mukey", "muname": "mu.muname", "areasymbol": "l.areasymbol",
         "areaname": "l.areaname"}.get(c, ("c." if c in ("cokey", "compname", "comppct_r",
                                                          "majcompflag", "taxorder",
                                                          "taxsubgrp", "hydgrp") else "h.") + c)
        for c in _COLUMNS)
    return (f"SELECT {cols} FROM mapunit mu "
            "INNER JOIN legend l ON l.lkey = mu.lkey "
            "INNER JOIN component c ON c.mukey = mu.mukey "
            "LEFT JOIN chorizon h ON h.cokey = c.cokey "
            "WHERE mu.mukey IN (SELECT * FROM SDA_Get_Mukey_from_intersection_with_WktWgs84("
            f"'point({lon:.6f} {lat:.6f})')) "
            "ORDER BY c.comppct_r DESC, c.cokey, h.hzdept_r")


def _http_post(url: str, body: bytes) -> str:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": _USER_AGENT, "Content-Type": "application/json"})
    timeout = net_timeout()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed host)
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        try:
            detail = " ".join(e.read().decode("utf-8", errors="replace").split())[:300]
        except Exception:
            detail = ""
        raise SsurgoError(f"Soil Data Access answered HTTP {e.code}: {detail or e.reason}") \
            from None
    except TimeoutError:
        raise SsurgoError(f"Soil Data Access did not answer within {timeout:g} s. Try again, "
                          "or raise APSIM_MCP_NET_TIMEOUT.") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SsurgoError(f"could not reach Soil Data Access ({reason}).") from None


def run_query(sql: str) -> str:
    return _http_post(SDA_URL, json.dumps({"query": sql, "format": "JSON+COLUMNNAME"})
                      .encode("utf-8"))


def parse_table(text: str) -> list[dict[str, Any]]:
    """Rows of an SDA ``JSON+COLUMNNAME`` reply as dicts. Numbers become floats, blanks
    NaN. An empty reply (``{}``) is no rows."""
    try:
        doc = json.loads(text or "{}")
    except ValueError:
        raise SsurgoError("Soil Data Access did not return JSON. It said: "
                          f"{' '.join((text or '').split())[:300]}") from None
    table = doc.get("Table") if isinstance(doc, dict) else None
    if not table:
        return []
    names = [str(n) for n in table[0]]
    rows = []
    for raw in table[1:]:
        row: dict[str, Any] = {}
        for k, v in zip(names, raw, strict=False):
            if k in _NUMERIC:
                try:
                    row[k] = float(v) if v not in (None, "") else NAN
                except (TypeError, ValueError):
                    row[k] = NAN
            else:
                row[k] = v
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# components and horizons
# ---------------------------------------------------------------------------
def _nan(v: Any) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def _has_data(h: dict[str, Any]) -> bool:
    """A horizon is usable if it has measured water limits, or the texture the PTF needs."""
    measured = not any(_nan(h.get(k)) for k in ("wthirdbar_r", "wfifteenbar_r"))
    texture = not any(_nan(h.get(k)) for k in ("sandtotal_r", "claytotal_r"))
    depths = not any(_nan(h.get(k)) for k in ("hzdept_r", "hzdepb_r")) and \
        h["hzdepb_r"] > h["hzdept_r"]
    return depths and (measured or texture)


def components(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group rows into components, largest share first, each with its horizons."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = str(r.get("cokey"))
        c = out.get(key)
        if c is None:
            c = out[key] = {k: r.get(k) for k in ("mukey", "muname", "areasymbol",
                                                  "areaname", "cokey", "compname",
                                                  "comppct_r", "majcompflag", "taxorder",
                                                  "taxsubgrp", "hydgrp")}
            c["horizons"] = []
        if not _nan(r.get("hzdept_r")):
            c["horizons"].append({k: r.get(k) for k in _COLUMNS[11:]})
    comps = list(out.values())
    for c in comps:
        c["horizons"].sort(key=lambda h: h["hzdept_r"])
        c["usable"] = any(_has_data(h) for h in c["horizons"])
    comps.sort(key=lambda c: -(c["comppct_r"] if not _nan(c["comppct_r"]) else 0))
    return comps


def pick_component(comps: list[dict[str, Any]], name: Optional[str]) -> dict[str, Any]:
    if name:
        want = name.strip().lower()
        hits = [c for c in comps if str(c.get("compname") or "").strip().lower() == want]
        if not hits:
            have = ", ".join(sorted({str(c.get("compname")) for c in comps})) or "none"
            raise SsurgoError(f"no component named '{name}' at this point (it has: {have}).")
        hits = [c for c in hits if c["usable"]]  # two components can share a name
        if not hits:
            raise SsurgoError(f"SSURGO has no horizon data for component '{name}' here.")
        return hits[0]
    usable = [c for c in comps if c["usable"]]
    if not usable:
        raise SsurgoError("SSURGO has no soil horizon data at this point (it may be water, "
                          "urban land or rock outcrop). Move the point, or use "
                          "source='isric'.")
    major = [c for c in usable if str(c.get("majcompflag") or "").lower().startswith("y")]
    return (major or usable)[0]


def usable_horizons(horizons: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Leading horizons without data (e.g. a thin O horizon) are dropped and the rest moved
    up; the profile stops at the first later horizon without data (e.g. bedrock)."""
    notes: list[str] = []
    hz = list(horizons)
    dropped = []
    while hz and not _has_data(hz[0]):
        dropped.append(hz.pop(0))
    if not hz:
        return [], notes
    keep = []
    for h in hz:
        if not _has_data(h):
            notes.append(f"The profile stops at {h['hzdept_r'] * 10:g} mm, where horizon "
                         f"{h.get('hzname') or '?'} has no data (often bedrock).")
            break
        keep.append(dict(h))
    shift = keep[0]["hzdept_r"]
    if dropped and shift > 0:
        notes.append(f"The top {shift:g} cm ({', '.join(str(d.get('hzname') or '?') for d in dropped)}) "
                     "has no data and was left out; the layers below start at the surface.")
    for h in keep:
        h["hzdept_r"] -= shift
        h["hzdepb_r"] -= shift
    return keep, notes


def layer_edges(depth_mm: float) -> list[float]:
    """Layer thicknesses (mm) from the standard set, down to ``depth_mm``."""
    depth = min(depth_mm, MAX_DEPTH_MM)
    th: list[float] = []
    top = 0.0
    for t in STANDARD_LAYERS_MM:
        if top + t >= depth - 1e-9:
            break
        th.append(float(t))
        top += t
    th.append(round(depth - top, 1))
    if len(th) > 1 and th[-1] < MIN_LAST_LAYER_MM:
        last = th.pop()
        th[-1] += last
    return th


def _weighted(horizons: list[dict[str, Any]], key: str, top: float, bottom: float) -> float:
    """Thickness-weighted mean of ``key`` over [top, bottom) mm, skipping blanks."""
    tot = w = 0.0
    for h in horizons:
        a, b = h["hzdept_r"] * 10, h["hzdepb_r"] * 10
        ov = min(b, bottom) - max(a, top)
        v = h.get(key)
        if ov > 0 and not _nan(v):
            tot += v * ov
            w += ov
    return tot / w if w else NAN


# ---------------------------------------------------------------------------
# Saxton & Rawls (2006) pedotransfer functions
# ---------------------------------------------------------------------------
def saxton_rawls(sand_pct: float, clay_pct: float, om_pct: float) -> dict[str, float]:
    """LL15, DUL, SAT (v/v), BD (g/cc) and KS (mm/day) from texture and organic matter.
    Saxton, K.E. and Rawls, W.J. (2006) Soil Sci. Soc. Am. J. 70:1569-1578, eqs 1-3, 5-6,
    15-16 (no density or gravel adjustment)."""
    s, c = sand_pct / 100.0, clay_pct / 100.0
    om = min(max(0.0 if _nan(om_pct) else om_pct, 0.0), 8.0)
    t1500 = -0.024 * s + 0.487 * c + 0.006 * om + 0.005 * s * om - 0.013 * c * om \
        + 0.068 * s * c + 0.031
    # The equation reaches 0 and below in nearly pure sand, where the log further down fails.
    ll15 = max(t1500 + (0.14 * t1500 - 0.02), MIN_LL15)
    t33 = -0.251 * s + 0.195 * c + 0.011 * om + 0.006 * s * om - 0.027 * c * om \
        + 0.452 * s * c + 0.299
    dul = t33 + (1.283 * t33 * t33 - 0.374 * t33 - 0.015)
    ts33 = 0.278 * s + 0.034 * c + 0.022 * om - 0.018 * s * om - 0.027 * c * om \
        - 0.584 * s * c + 0.078
    s33 = ts33 + (0.636 * ts33 - 0.107)
    sat = dul + s33 - 0.097 * s + 0.043
    bd = (1.0 - sat) * 2.65
    lam = (math.log(dul) - math.log(ll15)) / (math.log(1500) - math.log(33))
    ks_mm_h = 1930.0 * max(sat - dul, 1e-6) ** (3.0 - lam)
    return {"LL15": ll15, "DUL": dul, "SAT": sat, "BD": bd, "KS": ks_mm_h * 24.0}


# SSURGO column -> (saxton_rawls key, factor from that key's unit to SSURGO's).
_PTF_COLUMNS = {"dbthirdbar_r": ("BD", 1.0), "wfifteenbar_r": ("LL15", 100.0),
                "wthirdbar_r": ("DUL", 100.0), "wsatiated_r": ("SAT", 100.0),
                "ksat_r": ("KS", 1 / 86.4)}


def fill_blanks(horizons: list[dict[str, Any]]) -> list[str]:
    """Fill each horizon's blank organic matter, BD, water limits and Ksat in place, before
    the layers are averaged, so that a layer doesn't take them from the horizon next to it.
    A horizon with no texture can't be estimated and stays blank.
    ``h["filled"]`` names what was estimated. Returns notes."""
    notes: list[str] = []
    above = NAN
    for h in horizons:
        if _nan(h["om_r"]):
            h["om_r"] = 0.1 if _nan(above) else max(0.1, above * 0.5)
            notes.append(f"Horizon {h.get('hzname') or '?'} has no organic matter in SSURGO; "
                         f"{h['om_r']:.2f}% was used.")
        above = h["om_r"]
        blank = [c for c in _PTF_COLUMNS if _nan(h[c])]
        h["filled"] = set()
        if blank and not _nan(h["sandtotal_r"]) and not _nan(h["claytotal_r"]):
            est = saxton_rawls(h["sandtotal_r"], h["claytotal_r"], h["om_r"])
            for c in blank:
                key, scale = _PTF_COLUMNS[c]
                h[c] = est[key] * scale
                h["filled"].add(key)
    return notes


# ---------------------------------------------------------------------------
def map_component(comp: dict[str, Any], lat: float, lon: float) -> dict[str, Any]:
    """An APSIM soil (``apsoil.map_soil``'s shape) from one SSURGO component."""
    horizons, notes = usable_horizons(comp["horizons"])
    if not horizons:
        raise SsurgoError(f"SSURGO component '{comp.get('compname')}' has no usable horizons.")
    th = layer_edges(horizons[-1]["hzdepb_r"] * 10)
    if horizons[-1]["hzdepb_r"] * 10 > MAX_DEPTH_MM:
        notes.append(f"SSURGO describes this soil below {MAX_DEPTH_MM} mm; the profile stops "
                     f"at {MAX_DEPTH_MM} mm.")
    n = len(th)
    edges = [sum(th[:i]) for i in range(n + 1)]
    notes += fill_blanks(horizons)
    lay = {k: [_weighted(horizons, k, edges[i], edges[i + 1]) for i in range(n)]
           for k in _COLUMNS[14:]}

    bd, ll15, dul, sat, ks = [], [], [], [], []
    meta: dict[str, list[str]] = {k: [] for k in ("BD", "LL15", "DUL", "SAT", "KS")}
    adjusted: list[str] = []
    borrowed: list[str] = []
    columns = {key: c for c, (key, _) in _PTF_COLUMNS.items()}
    for i in range(n):
        inside = [h for h in horizons
                  if h["hzdept_r"] * 10 < edges[i + 1] and h["hzdepb_r"] * 10 > edges[i]]
        vals = {"BD": lay["dbthirdbar_r"][i], "LL15": lay["wfifteenbar_r"][i] / 100.0,
                "DUL": lay["wthirdbar_r"][i] / 100.0, "SAT": lay["wsatiated_r"][i] / 100.0,
                "KS": lay["ksat_r"][i] * 86.4}
        for k, v in vals.items():
            if _nan(v):
                raise SsurgoError(f"SSURGO layer {i + 1} has no {k} and no texture to "
                                  "estimate it from.")
            filled = [k in h["filled"] for h in inside]
            if any(_nan(h[columns[k]]) for h in inside):
                borrowed.append(f"layer {i + 1} {k}")
            meta[k].append(PTF_TAG if all(filled) else
                           f"{SOURCE_TAG} and {PTF_TAG}" if any(filled) else SOURCE_TAG)
        b = round(min(max(vals["BD"], 0.1), 2.2), 3)  # peat can be as light as 0.1
        if b != round(vals["BD"], 3):
            adjusted.append(f"layer {i + 1} BD changed from {vals['BD']:.2f} to {b:.2f}")
        max_sat = math.floor((1.0 - b / 2.65) * 1000) / 1000.0
        s_ = round(vals["SAT"], 3)
        d = round(vals["DUL"], 3)
        ll = round(vals["LL15"], 3)
        if s_ > max_sat:
            s_ = max_sat
            adjusted.append(f"layer {i + 1} SAT lowered to {s_:.3f} (the most BD {b:.2f} allows)")
        if d >= s_:
            d = round(s_ - 0.01, 3)
            adjusted.append(f"layer {i + 1} DUL lowered to {d:.3f}, below SAT")
        if ll >= d:
            ll = round(d - 0.01, 3)
            adjusted.append(f"layer {i + 1} LL15 lowered to {ll:.3f}, below DUL")
        bd.append(b)
        sat.append(s_)
        dul.append(d)
        ll15.append(max(ll, MIN_LL15))
        ks.append(round(max(vals["KS"], 0.1), 2))
    if adjusted:
        notes.append("Adjusted to pass APSIM's soil checks: " + "; ".join(adjusted[:6]) + ".")
    if borrowed:
        notes.append("Part of these layers has neither a value nor a texture in SSURGO, so the rest of "
                     f"the layer stands in for it: {', '.join(borrowed[:8])}.")
    if any(PTF_TAG in v for m in meta.values() for v in m):
        notes.append("Some water limits, BD or KS were blank in SSURGO and were estimated with "
                     "Saxton & Rawls (2006); each layer's metadata says which.")
    airdry = [round(ll15[i] * (0.5 if i == 0 else 0.8 if i == 1 else 1.0), 3) for i in range(n)]

    def opt(vals: list[float], nd: int = 2) -> Optional[list[float]]:
        return None if all(_nan(v) for v in vals) else \
            [NAN if _nan(v) else round(v, nd) for v in vals]

    physical: dict[str, Any] = {
        "Thickness": th, "BD": bd, "AirDry": airdry, "LL15": ll15, "DUL": dul, "SAT": sat,
        "KS": ks, "BDMetadata": meta["BD"], "AirDryMetadata": ["Estimated from LL15"] * n,
        "LL15Metadata": meta["LL15"], "DULMetadata": meta["DUL"],
        "SATMetadata": meta["SAT"], "KSMetadata": meta["KS"],
        "ParticleSizeSand": opt(lay["sandtotal_r"], 1),
        "ParticleSizeSilt": opt(lay["silttotal_r"], 1),
        "ParticleSizeClay": opt(lay["claytotal_r"], 1),
        "Rocks": None, "Texture": None, "RocksMetadata": None, "TextureMetadata": None,
    }
    for p in ("Sand", "Silt", "Clay"):
        physical[f"ParticleSize{p}Metadata"] = [SOURCE_TAG] * n \
            if physical[f"ParticleSize{p}"] else None
    carbon = [round(v / 1.724, 3) for v in lay["om_r"]]
    organic: dict[str, Any] = {
        "Thickness": th, "Carbon": carbon, "CarbonUnits": "Total",
        "CarbonMetadata": ["SSURGO organic matter / 1.724"] * n,
        "SoilCNRatio": [SOIL_CN] * n,
        "FBiom": [_FBIOM[min(i, len(_FBIOM) - 1)] for i in range(n)],
        "FInert": [_FINERT[min(i, len(_FINERT) - 1)] for i in range(n)],
        "FOM": apsoil._fom_from_root_wt(th, ROOT_WT), "FOMMetadata": None,
        "FOMCNRatio": ROOT_CN,
    }
    ph = [NAN if _nan(v) else round(v, 2) for v in lay["ph1to1h2o_r"]]
    if all(_nan(v) for v in ph):
        notes.append("SSURGO has no pH for this soil; APSIM fills missing pH with 7.0.")
    chemical: dict[str, Any] = {
        "Thickness": th, "PH": ph, "PHUnits": "Water", "PHMetadata": [SOURCE_TAG + " 1:1 water"] * n,
        "EC": opt(lay["ec_r"]), "ESP": None, "CEC": opt(lay["cec7_r"], 1),
        "ESPMetadata": None, "CLMetadata": None,
    }
    chemical["ECMetadata"] = [SOURCE_TAG] * n if chemical["EC"] else None
    chemical["CECMetadata"] = [SOURCE_TAG + " (pH 7)"] * n if chemical["CEC"] else None

    pct = comp.get("comppct_r")
    full = (f"{comp.get('compname')} ({'' if _nan(pct) else f'{pct:g}% of '}map unit "
            f"{comp.get('mukey')}, {comp.get('muname')}, {comp.get('areasymbol')})")
    state = str(comp.get("areasymbol") or "")[:2] or None
    info = {
        "SoilType": comp.get("taxsubgrp") or comp.get("taxorder"),
        "LocalName": comp.get("compname"), "Site": comp.get("muname"),
        "Region": comp.get("areaname"), "State": state, "Country": "USA",
        "Latitude": lat, "Longitude": lon,
        "DataSource": f"SSURGO via USDA NRCS Soil Data Access: mukey {comp.get('mukey')}, "
                      f"cokey {comp.get('cokey')}",
        "Comments": "Mapped by apsim-mcp. Crop LL = LL15 with generic KL and XF; organic "
                    "pools generic for cropped soils.",
        "ASCOrder": None, "ASCSubOrder": None, "ApsoilNumber": None, "NearestTown": None,
        "NaturalVegetation": None, "YearOfSampling": None, "LocationAccuracy": None,
    }
    notes.append("SSURGO has no runoff or evaporation settings, so CN2Bare, SummerCona, SummerU and "
                 "the rest are still the old soil's. Its hydrologic group is "
                 f"{comp.get('hydgrp') or 'not given'}.")
    notes.append("SSURGO has no crop lower limits: every crop gets LL = LL15, KL = 0.06 and "
                 "XF = 1. Organic pools (FBiom, FInert, FOM) use generic cropped-soil values.")
    return {
        "name": str(comp.get("compname") or "SSURGO soil"),
        "full_name": full, "soil": info, "physical": physical, "crops": {},
        "organic": organic, "chemical": chemical,
        "water_balance": {"Thickness": th, "SWCON": [SWCON] * n},
        "notes": notes, "component": {k: comp.get(k) for k in (
            "mukey", "muname", "areasymbol", "cokey", "compname", "comppct_r", "taxorder",
            "taxsubgrp", "hydgrp")},
    }


def generic_crop(profile: dict[str, Any]) -> dict[str, Any]:
    p = profile["physical"]
    n = len(p["Thickness"])
    return {"Thickness": list(p["Thickness"]), "LL": list(p["LL15"]), "KL": [0.06] * n,
            "XF": [1.0] * n, "LLMetadata": ["LL15 (SSURGO has no crop LL)"] * n,
            "KLMetadata": None, "XFMetadata": None}


def add_crops(profile: dict[str, Any], crop_keys: list[str]) -> None:
    """Give each crop key (e.g. 'wheat') the generic SoilCrop values."""
    for k in crop_keys:
        profile["crops"].setdefault(k, generic_crop(profile))


def fetch_soil(lat: float, lon: float, soil_name: Optional[str] = None) -> dict[str, Any]:
    """The SSURGO soil under (lat, lon) as an APSIM profile, plus ``components`` (every
    component of the map unit with its share) and ``query`` (the SQL sent)."""
    sql = point_query(lat, lon)
    rows = parse_table(run_query(sql))
    if not rows:
        raise SsurgoError(f"SSURGO has no map unit at ({lat}, {lon}). SSURGO covers the "
                          "United States and its territories; elsewhere use source='isric'.")
    comps = components(rows)
    comp = pick_component(comps, soil_name)
    profile = map_component(comp, lat, lon)
    profile["components"] = [
        {"name": c.get("compname"), "percent": None if _nan(c["comppct_r"]) else c["comppct_r"],
         "major": str(c.get("majcompflag") or "").lower().startswith("y"),
         "has_data": c["usable"]} for c in comps]
    profile["query"] = sql
    return profile


def provenance(profile: dict[str, Any]) -> str:
    depth = round(sum(profile["physical"]["Thickness"]))
    return f"SSURGO: {profile['full_name']}, 0-{depth / 10:g} cm"


def components_note(profile: dict[str, Any]) -> str:
    parts = []
    for c in profile.get("components", [])[:6]:
        pct = f" {c['percent']:g}%" if c.get("percent") is not None else ""
        parts.append(f"{c['name']}{pct}" + ("" if c.get("has_data") else " (no data)"))
    return ("This map unit's components: " + ", ".join(parts) + ". Pass soil_name to use "
            "another one.")
