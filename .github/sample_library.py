"""Makes a small finished library for the CI screenshot."""
import sys
from pathlib import Path

lib = Path(sys.argv[1])
d = lib / "2026-12-01_09-00-00"
(lib / "Thermodynamics").mkdir(parents=True)
d.mkdir(parents=True)
(lib / "Fluid Mechanics").mkdir()
(d / "status.txt").write_text("done")
(d / "transcript.txt").write_text("[00:00] Today, the Rankine cycle.\n[00:04] Problem set three is due next Monday.")
(d / "notes.md").write_text("# Rankine cycle\n\n## Summary\nIdeal cycle for steam power plants.\n\n## Key points\n- Pump, boiler, turbine, condenser\n- η = W_net / Q_in\n\n"
                            "## Key terms\n- **Isentropic**: constant entropy.\n\n## Deadlines\n- **Problem set 3**: due next Monday\n- **Midterm**: 20 January\n\n"
                            "## Flashcards\nQ: Rankine efficiency?\nA: η = W_net / Q_in\n")
