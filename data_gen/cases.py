def measurement_key(facts):
    """Conservative collision screen, not a proof of geometric equivalence."""
    return tuple(
        round(v, 7)
        for v in (
            facts["volume_mm3"],
            facts["area_mm2"],
            *facts["center_mm"],
            *facts.get("inertia_mm5", []),
            *facts["bounds"],
        )
    )
