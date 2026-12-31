"""APSoil: find characterised soils near a point and map one onto APSIM Next Gen arrays.

APSoil (https://apsoil.apsim.info) holds about 1,000 soils characterised in the field,
mostly Australian. Each soil has measured water limits and, per crop, a crop lower limit
(LL), a root water extraction rate (KL) and an exploration factor (XF).

This module is stdlib only (urllib + xml.etree). It builds the request URLs, fetches them,
parses the XML and maps one soil onto plain dicts of arrays named like the properties of
APSIM's soil nodes (Physical, SoilCrop, Organic, Chemical, WaterBalance). It never touches
the engine: ``engine.set_soil_apsoil`` writes the mapped dict into a loaded model.

The mapping follows what APSIM itself does when it imports an APSoil (Classic) soil:
Walkley-Black organic carbon x 1.3 = total carbon, pH in CaCl2 -> pH in water
(1.1045 x pH - 0.1375), SoilCN -> SoilCNRatio per layer, RootCN -> FOMCNRatio, and RootWt
spread down the profile with an exponential decline -> FOM (ApsimX Converter v52/v64 and
SoilUtilities).
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable
from typing import Any, Optional
from urllib.parse import quote, urlencode
from xml.etree import ElementTree as ET

BASE_URL = "https://apsoil.apsim.info"
NAN = float("nan")

# Physical metadata properties on the NG Physical node. Any we don't fill from APSoil is
# cleared (set to None) so stale notes from the old soil don't survive the swap.
_PHYSICAL_META = ("BDMetadata", "AirDryMetadata", "LL15Metadata", "DULMetadata",
                  "SATMetadata", "KSMetadata", "RocksMetadata", "TextureMetadata",
                  "ParticleSizeSandMetadata", "ParticleSizeSiltMetadata",
                  "ParticleSizeClayMetadata")
_WATER_BALANCE_SCALARS = ("SummerCona", "SummerU", "SummerDate", "WinterCona", "WinterU",
                          "WinterDate", "DiffusConst", "DiffusSlope", "Salb", "CN2Bare",
                          "CNRed", "CNCov", "DischargeWidth", "CatchmentArea")
_SOIL_FIELDS = ("RecordNumber", "ASCOrder", "ASCSubOrder", "SoilType", "LocalName", "Site",
                "NearestTown", "Region", "State", "Country", "NaturalVegetation",
                "ApsoilNumber", "Latitude", "Longitude", "LocationAccuracy",
                "YearOfSampling", "DataSource", "Comments")


# ---------------------------------------------------------------------------
# network
# ---------------------------------------------------------------------------
def net_timeout() -> float:
    """Seconds before a soil request gives up (APSIM_MCP_NET_TIMEOUT, default 45)."""
    try:
        return float(os.environ.get("APSIM_MCP_NET_TIMEOUT", "45"))
    except (TypeError, ValueError):
        return 45.0


def search_url(**params: Any) -> str:
    """The APSoil /search URL for these query parameters (None values are dropped)."""
    q = {k: v for k, v in params.items() if v is not None}
    return f"{BASE_URL}/search?" + urlencode(q, quote_via=quote)


def http_get(url: str) -> bytes:
    """GET ``url`` and return the body. Raises on HTTP errors and timeouts."""
    from urllib.request import Request, urlopen

    req = Request(url, headers={"User-Agent": "apsim-mcp", "Accept": "application/xml"})
    with urlopen(req, timeout=net_timeout()) as resp:  # noqa: S310 (fixed https host)
        return resp.read()


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------
def parse_xml(data: Any) -> ET.Element:
    """Parse an APSoil response. The service writes UTF-8 but some responses (and older
    files) declare ``encoding="utf-16"``, which expat rejects for UTF-8 bytes, so decode
    ourselves and drop the declaration."""
    if isinstance(data, bytes):
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = data.decode("utf-16")
        else:
            text = data.decode("utf-8-sig")
    else:
        text = str(data)
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
    root = ET.fromstring(text.strip())
    for el in root.iter():  # strip any namespace so tags read plainly
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(el: Optional[ET.Element], tag: str) -> Optional[str]:
    if el is None:
        return None
    child = el.find(tag)
    if child is None or child.text is None:
        return None
    s = child.text.strip()
    return s or None


def _num(s: Optional[str]) -> float:
    if s is None:
        return NAN
    try:
        return float(s)
    except ValueError:
        return NAN


def _scalar(el: Optional[ET.Element], tag: str) -> float:
    return _num(_text(el, tag))


def _doubles(el: Optional[ET.Element], tag: str) -> Optional[list[float]]:
    """``<tag><double>..</double>...</tag>`` -> floats (NaN for blanks). None if the tag
    is absent or empty."""
    if el is None:
        return None
    node = el.find(tag)
    if node is None:
        return None
    vals = [_num((d.text or "").strip() or None) for d in node.findall("double")]
    return vals or None


def _strings(el: Optional[ET.Element], tag: str) -> Optional[list[str]]:
    if el is None:
        return None
    node = el.find(tag)
    if node is None:
        return None
    vals = [(s.text or "").strip() for s in node.findall("string")]
    return vals or None


def _isnan(v: Any) -> bool:
    return isinstance(v, float) and v != v


def _all_nan(vals: Optional[list[float]]) -> bool:
    return not vals or all(_isnan(v) for v in vals)


def json_safe(v: Any) -> Any:
    """NaN -> None, recursively, so results serialise as JSON."""
    if isinstance(v, float):
        return None if v != v else v
    if isinstance(v, dict):
        return {k: json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [json_safe(x) for x in v]
    return v


# ---------------------------------------------------------------------------
# soil arithmetic
# ---------------------------------------------------------------------------
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def pawc_mm(thickness: list[float], ll: list[float], dul: list[float],
            xf: Optional[list[float]] = None) -> Optional[float]:
    """Plant available water capacity (mm): sum of max(DUL - LL, 0) x thickness. As in
    APSIM, layers at and below the first XF of 0 add nothing. None if lengths differ or a
    layer that counts has a blank."""
    if not thickness or not ll or not dul or not (len(thickness) == len(ll) == len(dul)):
        return None
    total = 0.0
    for i, th in enumerate(thickness):
        if xf is not None and i < len(xf) and xf[i] == 0:
            break
        if _isnan(ll[i]) or _isnan(dul[i]) or _isnan(th):
            return None
        total += max(dul[i] - ll[i], 0.0) * th
    return total


def map_concentration(values: list[float], from_th: list[float],
                      to_th: list[float]) -> list[float]:
    """Map a per-layer concentration onto other layers by depth-weighted average. Below the
    source profile the last value carries on."""
    if list(from_th) == list(to_th):
        return list(values)
    out: list[float] = []
    top = 0.0
    for th in to_th:
        bottom = top + th
        acc, src_top = 0.0, 0.0
        for v, sth in zip(values, from_th, strict=False):
            src_bottom = src_top + sth
            overlap = min(bottom, src_bottom) - max(top, src_top)
            if overlap > 0:
                acc += v * overlap
            src_top = src_bottom
        below = bottom - max(top, src_top)
        if below > 0 and values:
            acc += values[-1] * below
        out.append(acc / th if th else NAN)
        top = bottom
    return out


def fraction_full(thickness: list[float], ll15: list[float], dul: list[float],
                  initial_values: Optional[list[float]],
                  water_thickness: Optional[list[float]] = None) -> Optional[float]:
    """How full the starting profile is, relative to LL15 (0 = LL15, 1 = DUL), the way the
    APSIM Water node reports FractionFull. None if it can't be worked out."""
    if not initial_values or not thickness:
        return None
    iv = list(initial_values)
    if water_thickness and list(water_thickness) != list(thickness):
        iv = map_concentration(iv, list(water_thickness), list(thickness))
    if not (len(iv) == len(thickness) == len(ll15) == len(dul)):
        return None
    paw = sum((iv[i] - ll15[i]) * thickness[i] for i in range(len(thickness)))
    cap = sum((dul[i] - ll15[i]) * thickness[i] for i in range(len(thickness)))
    if cap <= 0 or _isnan(paw) or _isnan(cap):
        return None
    return round(min(max(paw / cap, 0.0), 1.0), 3)


def initial_water(ll15: list[float], dul: list[float], fraction: float) -> list[float]:
    """Starting volumetric water: each layer at ``fraction`` of the way from LL15 to DUL
    (APSIM's 'distribute evenly')."""
    return [lo + fraction * (hi - lo) for lo, hi in zip(ll15, dul, strict=False)]


def _fom_from_root_wt(thickness: list[float], root_wt: float) -> list[float]:
    """Spread a root/FOM total (kg/ha) down the profile, as ApsimX Converter v52 does."""
    depth = sum(thickness)
    cum, frac = 0.0, []
    for th in thickness:
        f_layer = min(1.0, (depth - cum) / th) if th else 0.0
        cum += th
        frac.append(f_layer * math.exp(-3.0 * min(1.0, cum / depth if depth else 0.0)))
    tot = sum(frac)
    return [root_wt * f / tot if tot else 0.0 for f in frac]


# ---------------------------------------------------------------------------
# search responses
# ---------------------------------------------------------------------------
def parse_names(data: Any) -> list[str]:
    """``output=Names`` -> full soil names."""
    root = parse_xml(data)
    return [(s.text or "").strip() for s in root.iter("string") if (s.text or "").strip()]


def parse_soil_infos(data: Any) -> list[dict[str, Any]]:
    """``output=ExtendedInfo`` -> one dict per soil."""
    root = parse_xml(data)
    out: list[dict[str, Any]] = []
    for si in root.iter("SoilInfo"):
        crops: dict[str, dict[str, Optional[list[float]]]] = {}
        crops_el = si.find("Crops")
        if crops_el is not None:
            for c in crops_el.findall("SoilCropInfo"):
                cname = (_text(c, "Name") or "").lower()
                if cname:
                    crops[cname] = {"LL": _doubles(c, "LL"), "KL": _doubles(c, "KL"),
                                    "XF": _doubles(c, "XF")}
        out.append({
            "name": _text(si, "Name"),
            "description": _text(si, "Description"),
            "soil_type": _text(si, "SoilType"),
            "latitude": _scalar(si, "Latitude"),
            "longitude": _scalar(si, "Longitude"),
            "asc_order": _text(si, "ASCOrder"),
            "asc_sub_order": _text(si, "ASCSubOrder"),
            "site": _text(si, "Site"),
            "region": _text(si, "Region"),
            "nearest_town": _text(si, "NearestTown"),
            "thickness": _doubles(si, "Thickness") or [],
            "ll15": _doubles(si, "LL15"),
            "dul": _doubles(si, "DUL"),
            "ph": _doubles(si, "PH"),
            "crops": crops,
        })
    return out


def summarise_info(info: dict[str, Any], lat: Optional[float] = None,
                   lon: Optional[float] = None) -> dict[str, Any]:
    """The compact row ``find_soils`` returns for one soil. Distance is computed here:
    the service always reports 0."""
    th = info.get("thickness") or []
    dist = None
    if lat is not None and lon is not None and not _isnan(info.get("latitude", NAN)) \
            and not _isnan(info.get("longitude", NAN)):
        dist = round(haversine_km(lat, lon, info["latitude"], info["longitude"]), 1)
    pawc: dict[str, Optional[float]] = {}
    for cname, c in sorted(info.get("crops", {}).items()):
        v = pawc_mm(th, c.get("LL") or [], info.get("dul") or [], c.get("XF"))
        pawc[cname] = None if v is None else round(v, 1)
    return json_safe({
        "name": info.get("name"),
        "distance_km": dist,
        "latitude": info.get("latitude"),
        "longitude": info.get("longitude"),
        "asc_order": info.get("asc_order"),
        "asc_sub_order": info.get("asc_sub_order"),
        "soil_type": info.get("soil_type"),
        "site": info.get("site"),
        "region": info.get("region"),
        "layers": len(th),
        "depth_mm": round(sum(th)) if th else None,
        "crops": sorted(info.get("crops", {})),
        "pawc_mm": pawc,
        "data_source": info.get("description"),
    })


def find_soils(lat: float, lon: float, radius_km: float = 30, limit: int = 10,
               fetch: Optional[Callable[[str], bytes]] = None) -> tuple[list[dict[str, Any]], str]:
    """Nearest APSoil soils to a point, closest first. Returns ``(rows, url)``."""
    url = search_url(latitude=lat, longitude=lon, radius=radius_km, numToReturn=int(limit),
                     output="ExtendedInfo")
    infos = parse_soil_infos((fetch or http_get)(url))
    rows = [summarise_info(i, lat, lon) for i in infos]
    rows.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] or 0.0))
    return rows[: int(limit)], url


# ---------------------------------------------------------------------------
# full soils
# ---------------------------------------------------------------------------
def parse_full_soils(data: Any) -> list[tuple[str, ET.Element]]:
    """``output=FullSoil`` (or an APSIM Classic soils file) -> ``[(full_name, <Soil>)]``.
    Walks nested Folder/folder elements; full_name is the folder path plus the soil name,
    e.g. 'Soils/Australia/Queensland/.../Red Chromosol (Billa Billa No066)'."""
    root = parse_xml(data)
    out: list[tuple[str, ET.Element]] = []

    def walk(el: ET.Element, prefix: str) -> None:
        for child in el:
            tag = child.tag
            name = (child.get("name") or "").strip()
            if tag == "Soil":
                full = _text(child, "FullName") or (prefix + name)
                out.append((full, child))
            elif tag.lower() == "folder":
                walk(child, prefix + name + "/")

    if root.tag == "Soil":
        name = (root.get("name") or "").strip()
        out.append((_text(root, "FullName") or name, root))
    else:
        walk(root, ((root.get("name") or "").strip() + "/") if root.get("name") else "")
    return out


def _carbon_to_total(oc: list[float], units: Optional[str]) -> tuple[list[float], Optional[str]]:
    """Organic carbon to total %, plus a note when converted. Raises on unknown units."""
    u = (units or "Total").strip()
    if u.lower() in ("total", "0"):
        return list(oc), None
    if u.lower() in ("walkleyblack", "walkley black", "1"):
        return [v * 1.3 for v in oc], "Organic carbon converted from Walkley-Black to total (x 1.3)."
    raise ValueError(f"unknown organic carbon units '{units}' (expected Total or WalkleyBlack)")


def _ph_to_water(ph: list[float], units: Optional[str]) -> tuple[list[float], Optional[str]]:
    """pH to 1:5 water, plus a note when converted. Raises on unknown units."""
    u = (units or "Water").strip()
    if u.lower() in ("water", "0"):
        return list(ph), None
    if u.lower() in ("cacl2", "1"):
        return ([v * 1.1045 - 0.1375 for v in ph],
                "pH converted from CaCl2 to 1:5 water (1.1045 x pH - 0.1375).")
    raise ValueError(f"unknown pH units '{units}' (expected Water or CaCl2)")


def map_soil(soil: ET.Element, full_name: Optional[str] = None) -> dict[str, Any]:
    """Map one APSoil ``<Soil>`` element onto APSIM Next Gen node properties.

    Returns a plain dict: ``name``, ``full_name``, ``soil`` (descriptive fields), and one
    dict per node (``physical``, ``crops`` {crop: {LL, KL, XF, ...}}, ``organic``,
    ``chemical``, ``water_balance`` or None) keyed by NG property names, plus ``notes``
    about unit conversions and gaps. A key set to None means "clear this property".
    Raises ValueError when the soil lacks the water limits or organic carbon APSIM needs.
    """
    name = (soil.get("name") or "").strip()
    notes: list[str] = []
    water = soil.find("Water")
    if water is None:
        raise ValueError(f"APSoil soil '{name}' has no Water section")
    th = _doubles(water, "Thickness") or []
    if not th:
        raise ValueError(f"APSoil soil '{name}' has no layer thicknesses")

    physical: dict[str, Any] = {"Thickness": th}
    for prop in ("BD", "AirDry", "LL15", "DUL", "SAT"):
        vals = _doubles(water, prop)
        if vals is None:
            raise ValueError(f"APSoil soil '{name}' has no {prop}")
        physical[prop] = vals
    ks = _doubles(water, "KS")
    if ks is None or _all_nan(ks):
        physical["KS"] = None
    elif any(_isnan(v) for v in ks):
        physical["KS"] = None
        notes.append("KS has gaps in APSoil, so it was left out (APSIM runs without KS).")
    else:
        physical["KS"] = ks
    for meta in _PHYSICAL_META:
        physical[meta] = _strings(water, meta)

    # Particle size, rocks and texture sit in Analysis but belong on Physical in NG. Only
    # carried over when Analysis uses the same layers as Water.
    analysis = soil.find("Analysis")
    a_th = _doubles(analysis, "Thickness") if analysis is not None else None
    same_layers = a_th is not None and a_th == th
    for prop in ("ParticleSizeSand", "ParticleSizeSilt", "ParticleSizeClay", "Rocks"):
        vals = _doubles(analysis, prop) if same_layers else None
        physical[prop] = None if _all_nan(vals) else vals
        if same_layers and physical[prop] is not None:
            physical[prop + "Metadata"] = _strings(analysis, prop + "Metadata")
    tex = _strings(analysis, "Texture") if same_layers else None
    physical["Texture"] = tex if tex and any(tex) else None

    crops: dict[str, dict[str, Any]] = {}
    for sc in water.findall("SoilCrop"):
        cname = (sc.get("name") or "").strip().lower()
        if not cname:
            continue
        c_th = _doubles(sc, "Thickness")
        entry = {"Thickness": c_th, "LL": _doubles(sc, "LL"), "KL": _doubles(sc, "KL"),
                 "XF": _doubles(sc, "XF"), "LLMetadata": _strings(sc, "LLMetadata"),
                 "KLMetadata": None, "XFMetadata": None}
        if entry["XF"] is None and entry["LL"] is not None:
            entry["XF"] = [1.0] * len(entry["LL"])  # APSoil leaves XF out when it is all 1
        crops[cname] = entry

    som = soil.find("SoilOrganicMatter")
    oc = _doubles(som, "OC")
    if som is None or _all_nan(oc):
        raise ValueError(f"APSoil soil '{name}' has no organic carbon (OC)")
    o_th = _doubles(som, "Thickness") or th
    carbon, note = _carbon_to_total(oc or [], _text(som, "OCUnits"))
    if note:
        notes.append(note)
    fbiom, finert = _doubles(som, "FBiom"), _doubles(som, "FInert")
    if _all_nan(fbiom) or _all_nan(finert):
        raise ValueError(f"APSoil soil '{name}' has no FBiom/FInert")
    soil_cn = _scalar(som, "SoilCN")
    if _isnan(soil_cn) or soil_cn <= 0:
        raise ValueError(f"APSoil soil '{name}' has no soil C:N ratio (SoilCN)")
    root_wt = _scalar(som, "RootWt")
    root_cn = _scalar(som, "RootCN")
    organic = {
        "Thickness": o_th,
        "Carbon": carbon,
        "CarbonUnits": "Total",
        "CarbonMetadata": _strings(som, "OCMetadata"),
        "SoilCNRatio": [soil_cn] * len(o_th),
        "FBiom": fbiom,
        "FInert": finert,
        "FOM": _fom_from_root_wt(o_th, 0.0 if _isnan(root_wt) else root_wt),
        "FOMMetadata": None,
    }
    if not _isnan(root_cn):
        organic["FOMCNRatio"] = root_cn
    gaps = [k for k in ("Carbon", "FBiom", "FInert") if any(_isnan(v) for v in organic[k])]
    if gaps:
        notes.append(f"APSoil has blank layers in {', '.join(gaps)}; fill them on the Organic node "
                     "before trusting nitrogen or carbon results.")

    ph = _doubles(analysis, "PH")
    c_th = a_th or th
    if _all_nan(ph):
        ph = [NAN] * len(c_th)
        notes.append("APSoil has no pH for this soil; APSIM fills missing pH with 7.0.")
    else:
        ph, note = _ph_to_water(ph or [], _text(analysis, "PHUnits"))
        if note:
            notes.append(note)
        if any(_isnan(v) for v in ph):
            notes.append("pH is missing in some layers; APSIM fills those with 7.0.")
    chemical: dict[str, Any] = {"Thickness": c_th, "PH": ph, "PHUnits": "Water",
                                "PHMetadata": _strings(analysis, "PHMetadata")}
    for prop in ("EC", "ESP", "CEC"):
        vals = _doubles(analysis, prop)
        chemical[prop] = None if _all_nan(vals) else vals
        chemical[prop + "Metadata"] = _strings(analysis, prop + "Metadata") if chemical[prop] else None
    chemical["CLMetadata"] = None

    sw = soil.find("SoilWater")
    water_balance: Optional[dict[str, Any]] = None
    if sw is not None:
        water_balance = {"Thickness": _doubles(sw, "Thickness") or th,
                         "SWCON": _doubles(sw, "SWCON")}
        for prop in _WATER_BALANCE_SCALARS:
            raw = _text(sw, prop)
            if raw is None:
                continue
            if prop in ("SummerDate", "WinterDate"):
                water_balance[prop] = raw
            elif not _isnan(_num(raw)):
                water_balance[prop] = _num(raw)
        if _all_nan(water_balance["SWCON"]):
            water_balance["SWCON"] = None
    else:
        notes.append("APSoil has no SoilWater section for this soil; the model keeps the runoff, "
                     "evaporation and drainage settings it had.")

    info: dict[str, Any] = {}
    for f in _SOIL_FIELDS:
        raw = _text(soil, f)
        if raw is None:
            if f not in ("Latitude", "Longitude", "RecordNumber"):  # numbers can't be cleared
                info[f] = None  # else the old soil's text stays
        elif f in ("Latitude", "Longitude"):
            info[f] = _num(raw)
        elif f == "RecordNumber":
            try:
                info[f] = int(float(raw))
            except ValueError:
                pass
        else:
            info[f] = raw

    return {
        "name": name,
        "full_name": full_name or _text(soil, "FullName") or name,
        "soil": info,
        "physical": physical,
        "crops": crops,
        "organic": organic,
        "chemical": chemical,
        "water_balance": water_balance,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# consistency checks (the same limits APSIM's Soil.Check applies at run start)
# ---------------------------------------------------------------------------
def _lt(a: float, b: float) -> bool:
    return round(a, 3) < round(b, 3)


def _gt(a: float, b: float) -> bool:
    return round(a, 3) > round(b, 3)


def check_profile(profile: dict[str, Any], crops: Optional[list[str]] = None) -> list[str]:
    """Problems that would stop APSIM running this soil, as plain messages. Empty = fine.
    ``crops`` limits the per-crop checks to the crops that will be written."""
    p = profile["physical"]
    th = p["Thickness"]
    n = len(th)
    probs: list[str] = []
    if any(_isnan(t) or t <= 0 for t in th):
        probs.append("layer thicknesses must all be > 0")
    for prop in ("BD", "AirDry", "LL15", "DUL", "SAT", "KS"):
        vals = p.get(prop)
        if vals is not None and len(vals) != n:
            probs.append(f"{prop} has {len(vals)} values for {n} layers")
    if probs:
        return probs
    for i in range(n):
        L = i + 1
        bd, ad, ll15, dul, sat = (p[k][i] for k in ("BD", "AirDry", "LL15", "DUL", "SAT"))
        if any(_isnan(v) for v in (bd, ad, ll15, dul, sat)):
            probs.append(f"layer {L}: BD, AirDry, LL15, DUL or SAT is missing")
            continue
        if _lt(ad, 0):
            probs.append(f"layer {L}: AirDry {ad:.3f} is below 0")
        if _lt(ll15, ad):
            probs.append(f"layer {L}: LL15 {ll15:.3f} is below AirDry {ad:.3f}")
        if _lt(dul, ll15):
            probs.append(f"layer {L}: DUL {dul:.3f} is below LL15 {ll15:.3f}")
        if _lt(sat, dul):
            probs.append(f"layer {L}: SAT {sat:.3f} is below DUL {dul:.3f}")
        max_sat = round(1.0 - bd / 2.65, 3)
        if _gt(sat, max_sat):
            probs.append(f"layer {L}: SAT {sat:.3f} is above {max_sat:.3f}, the most BD {bd:.3f} allows")
        if _gt(bd, 2.65) or _lt(bd, 0.1):
            probs.append(f"layer {L}: BD {bd:.3f} is outside 0.1-2.65 g/cc")
        ks = p.get("KS")
        if ks is not None and (_isnan(ks[i]) or _lt(ks[i], 0) or (i < n - 1 and ks[i] == 0)):
            probs.append(f"layer {L}: KS must be > 0")

    for cname in (crops if crops is not None else sorted(profile["crops"])):
        c = profile["crops"].get(cname)
        if c is None:
            continue
        if c.get("Thickness") and c["Thickness"] != th:
            probs.append(f"{cname}: crop layers {c['Thickness']} differ from the soil layers {th}")
            continue
        for prop in ("LL", "KL", "XF"):
            vals = c.get(prop)
            if vals is None or len(vals) != n:
                probs.append(f"{cname}: {prop} has {0 if vals is None else len(vals)} values for {n} layers")
        if any(f"{cname}: " in s and "values for" in s for s in probs):
            continue
        for i in range(n):
            L = i + 1
            ll, kl, xf = c["LL"][i], c["KL"][i], c["XF"][i]
            if _isnan(ll) or _isnan(kl) or _isnan(xf):
                probs.append(f"{cname} layer {L}: LL, KL or XF is missing")
                continue
            if _lt(ll, p["AirDry"][i]):
                probs.append(f"{cname} layer {L}: LL {ll:.3f} is below AirDry {p['AirDry'][i]:.3f}")
            elif _gt(ll, p["DUL"][i]):
                probs.append(f"{cname} layer {L}: LL {ll:.3f} is above DUL {p['DUL'][i]:.3f}")
            if _lt(kl, 0) or _gt(kl, 1):
                probs.append(f"{cname} layer {L}: KL {kl:.3f} is not between 0 and 1")
            if _lt(xf, 0) or _gt(xf, 1):
                probs.append(f"{cname} layer {L}: XF {xf:.3f} is not between 0 and 1")
        if sum(v for v in c["XF"] if not _isnan(v)) <= 0:
            probs.append(f"{cname}: XF sums to 0, so roots can't reach any layer")

    o = profile["organic"]
    for prop in ("Carbon", "SoilCNRatio", "FBiom", "FInert", "FOM"):
        if len(o[prop]) != len(o["Thickness"]):
            probs.append(f"organic {prop} has {len(o[prop])} values for {len(o['Thickness'])} layers")
    ch = profile["chemical"]
    if len(ch["PH"]) != len(ch["Thickness"]):
        probs.append(f"pH has {len(ch['PH'])} values for {len(ch['Thickness'])} layers")
    for i, v in enumerate(ch["PH"]):
        if not _isnan(v) and (_lt(v, 3.5) or _gt(v, 11)):
            probs.append(f"layer {i + 1}: pH {v:.2f} is outside 3.5-11")
    return probs


# ---------------------------------------------------------------------------
# crops: APSoil names are lower case ('wheat'); NG SoilCrop nodes are '<Plant>Soil'
# ---------------------------------------------------------------------------
def crop_key(soilcrop_node_name: str) -> str:
    """'WheatSoil' -> 'wheat'."""
    n = soilcrop_node_name.strip()
    if n.lower().endswith("soil") and len(n) > 4:
        n = n[:-4]
    return n.lower()


def match_crops(profile: dict[str, Any], soilcrop_nodes: list[str],
                plants: list[str]) -> tuple[dict[str, Optional[str]], list[str]]:
    """Decide what each SoilCrop node in the model gets.

    Returns ``(assign, missing)``: ``assign`` maps node name -> APSoil crop key, or None
    when the soil has no data for it (then it gets APSIM's defaults: LL = LL15, KL = 0.06,
    XF = 1). ``missing`` lists the model's plants (e.g. 'Wheat') the soil has no data for;
    callers should refuse to apply the soil in that case."""
    have = set(profile["crops"])
    plant_keys = {p.lower(): p for p in plants}
    assign: dict[str, Optional[str]] = {}
    missing: list[str] = []
    for node in soilcrop_nodes:
        key = crop_key(node)
        if key in have:
            assign[node] = key
        else:
            assign[node] = None
            if key in plant_keys:
                missing.append(plant_keys[key])
    return assign, missing


def missing_crop_message(profile: dict[str, Any], missing: list[str]) -> str:
    have = ", ".join(sorted(profile["crops"])) or "none"
    return (f"APSoil soil '{profile['full_name']}' has no crop parameters for "
            f"{', '.join(missing)} (it has: {have}). Pick another soil with find_soils, "
            "or use a model for one of the crops it has.")


def default_crop(profile: dict[str, Any]) -> dict[str, Any]:
    """APSIM's fill-in values for a SoilCrop the soil has no data for."""
    p = profile["physical"]
    n = len(p["Thickness"])
    return {"LL": list(p["LL15"]), "KL": [0.06] * n, "XF": [1.0] * n,
            "LLMetadata": None, "KLMetadata": None, "XFMetadata": None}


# ---------------------------------------------------------------------------
# one soil, end to end
# ---------------------------------------------------------------------------
def fetch_soil(soil_name: Optional[str] = None, lat: Optional[float] = None,
               lon: Optional[float] = None, radius_km: float = 30,
               fetch: Optional[Callable[[str], bytes]] = None) -> dict[str, Any]:
    """Fetch one APSoil soil and map it (``map_soil``). By name if given (a full name like
    'Soils/Australia/...' or part of one), else the nearest soil to lat/lon within
    ``radius_km``. Adds ``distance_km`` (None without lat/lon) and ``url``."""
    get = fetch or http_get
    if soil_name:
        if "/" in soil_name:
            full = soil_name.strip()
        else:
            names = parse_names(get(search_url(name=soil_name.strip(), output="Names")))
            exact = [n for n in names if n.rsplit("/", 1)[-1] == soil_name.strip()]
            if len(exact) == 1:
                names = exact
            if not names:
                raise ValueError(f"no APSoil soil matches '{soil_name}'")
            if len(names) > 1:
                shown = "; ".join(names[:10]) + (" ..." if len(names) > 10 else "")
                raise ValueError(f"'{soil_name}' matches {len(names)} APSoil soils; pass the "
                                 f"full name. Matches: {shown}")
            full = names[0]
    elif lat is not None and lon is not None:
        names = parse_names(get(search_url(latitude=lat, longitude=lon, radius=radius_km,
                                           numToReturn=1, output="Names")))
        if not names:
            raise ValueError(f"no APSoil soil within {radius_km:g} km of ({lat}, {lon}). Try "
                             "find_soils with a larger radius_km, or source='isric'.")
        full = names[0]
    else:
        raise ValueError("give soil_name, or lat and lon")

    url = search_url(fullName=full, output="FullSoil")
    soils = parse_full_soils(get(url))
    if not soils:
        raise ValueError(f"APSoil returned no soil for '{full}'")
    profile = map_soil(soils[0][1], full_name=full)
    dist = None
    s_lat, s_lon = profile["soil"].get("Latitude"), profile["soil"].get("Longitude")
    if lat is not None and lon is not None and s_lat is not None and s_lon is not None \
            and not _isnan(s_lat) and not _isnan(s_lon):
        dist = round(haversine_km(lat, lon, s_lat, s_lon), 1)
    profile["distance_km"] = dist
    profile["url"] = url
    return profile


def provenance(profile: dict[str, Any]) -> str:
    """'APSoil: <full name> (<d> km from requested point)'."""
    s = f"APSoil: {profile['full_name']}"
    if profile.get("distance_km") is not None:
        s += f" ({profile['distance_km']:g} km from requested point)"
    return s
