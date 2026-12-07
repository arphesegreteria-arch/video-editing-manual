"""Index one local, allowlisted B-roll folder for Italian visual searches."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bridge.broll_visual import build_index
from bridge.config import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Configurazione locale del bridge")
    parser.add_argument("--folder", required=True, type=Path, help="Cartella B-roll dentro media_roots")
    parser.add_argument("--image-model", default=os.environ.get("ARPHE_BROLL_IMAGE_MODEL"),
                        type=Path, help="Snapshot locale sentence-transformers/clip-ViT-B-32")
    parser.add_argument("--text-model", default=os.environ.get("ARPHE_BROLL_TEXT_MODEL"),
                        type=Path, help="Snapshot locale sentence-transformers/clip-ViT-B-32-multilingual-v1")
    args = parser.parse_args()
    if not args.image_model or not args.text_model:
        parser.error("specificare i due snapshot locali con --image-model/--text-model o ARPHE_BROLL_*_MODEL")
    report = build_index(load_config(args.config), args.folder, args.image_model, args.text_model)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["segments"] else 1


if __name__ == "__main__":
    sys.exit(main())
