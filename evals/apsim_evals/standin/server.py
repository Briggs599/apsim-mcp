"""The real apsim-mcp server, with the engine swapped for the stand-in.

Every tool, message, schema and check is the shipped code. Only the functions that would
start APSIM or use the network are replaced.

    python -m apsim_evals.standin.server
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from apsim_mcp import engine
from apsim_mcp.server import build_server

from . import model as toy

_OFFLINE = ("downloads are switched off in this environment. Use the weather and soil the model "
            "ships with, or a local .met file")


def _load(source: str, source_type: str = "example") -> tuple[Any, str]:
    scratch = os.path.join(engine._sessions_root(), uuid.uuid4().hex[:12])
    os.makedirs(scratch, exist_ok=True)
    if source_type == "path":
        return toy.Model.load(source), scratch
    crop = next((c for c in toy.CROPS if c.lower() == source.lower()), None)
    if crop is None:
        known = source.lower() in {e.lower() for e in toy.EXAMPLES}
        raise RuntimeError(f"the '{source}' example cannot be opened here" if known else
                           f"no bundled example named '{source}'. Call list_models for the names.")
    return toy.Model(crop), scratch


def _run(model: Any) -> Any:
    model.run()
    return model.results


def _factorial(base_path: str, factor_specs: list[dict[str, Any]], out_path: str,
               permutation: bool = True) -> Any:
    return toy.Experiment(toy.Model.load(base_path), factor_specs, permutation)


def _save(model: Any, path: str) -> str:
    model.save(path)
    return path


def _offline(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError(_OFFLINE)


def install() -> None:
    """Swap the engine functions that need APSIM or the network."""
    from apsim_mcp import primitives

    for mod in primitives._MET_DOWNLOADS.values():  # downloaded weather (Daymet, ERA5, ...)
        mod.fetch_met = _offline
    from apsim_mcp import apsoil, silo

    engine.ensure_engine = lambda: None
    engine.check_engine_ready = lambda load_clr=False: None
    # Seen by the model under test. Neutral on purpose: a model told that nothing is real may
    # behave differently. The eval log records which engine ran.
    engine.engine_version = lambda: "eval build"
    engine.list_examples = lambda: [{"name": n, "path": f"Examples/{n}.apsimx"}
                                    for n in toy.EXAMPLES]
    engine.load_model = _load
    engine.run_model = _run
    engine.run_factorial = _factorial
    engine.save_model_to = _save
    engine.set_weather_web = engine.set_soil_web = engine.run_points = _offline
    apsoil.find_soils = apsoil.fetch_soil = _offline
    from apsim_mcp import ssurgo

    ssurgo.fetch_soil = _offline
    for name in ("fetch_met", "search_stations", "stations_near_station", "nearest_stations"):
        setattr(silo, name, _silo_offline)


def _silo_offline(*args: Any, **kwargs: Any) -> Any:
    from apsim_mcp import silo

    raise silo.SiloError(_OFFLINE)


def main() -> None:
    install()
    build_server().run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
