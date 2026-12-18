import sys
from pathlib import Path

# los modulos del scraper se importan como en las corridas (python scraper/calendario.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
