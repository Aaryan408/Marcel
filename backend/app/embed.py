from functools import lru_cache

import numpy as np

from .config import settings


def from_disk_first(load):
    """Run a function that loads a model without asking the download site, which can hang even when the files are here. Go online only if that fails."""
    from huggingface_hub import constants
    before = constants.HF_HUB_OFFLINE
    constants.HF_HUB_OFFLINE = True
    try:
        return load()
    except Exception:  # not downloaded yet
        constants.HF_HUB_OFFLINE = False
        return load()
    finally:
        constants.HF_HUB_OFFLINE = before


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding
    return from_disk_first(lambda: TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(settings.data_dir / "models"), threads=settings.worker_threads))


def passages(texts: list[str]) -> list[np.ndarray]:
    return list(_model().embed(texts, batch_size=16))


def query(text: str) -> np.ndarray:
    return next(iter(_model().query_embed([text])))
