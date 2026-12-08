from __future__ import annotations

from pathlib import Path

GCODE_MOVES = 100_000

TEMPERATURE_LINES = (
    "ok T:210.04 /210.00 B:52.00 /52.00 @:85 B@:31",
    "T:210.1 /210.0 B:52.1 /52.0",
    "ok T0:210.04 /210.00 T1:205.00 /205.00 B:52.00 /52.00",
    " T:209.9 /210.0 B:51.9 /52.0",
) * 25


def write_gcode(path: Path, moves: int = GCODE_MOVES) -> Path:
    """Write a deterministic G-code file with moves, arcs and layer changes."""
    lines = ["; generated performance fixture", "M82", "G90", "G28", "G92 E0"]
    extrusion = 0.0

    for index in range(moves):
        x = (index % 200) * 0.4
        y = ((index // 200) % 200) * 0.4
        z = (index // 400) * 0.2
        extrusion += 0.02
        lines.append(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} E{extrusion:.5f} F1800")

        if index % 50 == 0:
            lines.append(
                f"G2 X{x + 0.5:.3f} Y{y + 0.5:.3f} I0.25 J0.25 "
                f"E{extrusion + 0.01:.5f} F1800"
            )

    lines.extend(["M104 S0", "M140 S0"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def create_storage_tree(base: Path, folders: int = 20, files: int = 50) -> Path:
    """Create a deterministic folder tree of G-code files for storage benchmarks."""
    for folder_index in range(folders):
        folder = base / f"folder{folder_index:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        for file_index in range(files):
            (folder / f"part{file_index:02d}.gcode").write_text(
                "G1 X0 Y0\n", encoding="utf-8"
            )
    return base
