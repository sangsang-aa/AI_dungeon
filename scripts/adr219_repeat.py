"""Fixed two-pair follow-up, isolated from the first six pairs."""
from pathlib import Path
import sys
from scripts import adr219_retreat_live as trial

if __name__ == "__main__":
    trial.IDS = (5, 6)
    trial.ORDERS = ("assist base", "base assist")
    trial.run(Path("artifacts/adr219_retreat/repeat01"), "--live" in sys.argv)
