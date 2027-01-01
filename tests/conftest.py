"""Die Skripte liegen nicht in einem Paket, sondern direkt im App-Ordner."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "classroom_sync" / "app"))
