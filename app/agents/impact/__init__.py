"""Impact Analyst: locates real call sites for affected dependencies."""
from app.agents.impact.analyst import ImpactNote, find_call_sites

__all__ = ["ImpactNote", "find_call_sites"]
