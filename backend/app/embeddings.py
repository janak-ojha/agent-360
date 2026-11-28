"""Pinned, CPU-only Sentence Transformers embeddings. Inference stays offline."""
from functools import lru_cache
from pathlib import Path
from threading import RLock
import os

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
DIMENSIONS = 384
COLLECTION_SUFFIX = "minilm_l6_v2_" + REVISION[:8]
MIN_SIMILARITY = 0.30  # Initial relevance floor, not a calibrated probability.
_lock = RLock()


class EmbeddingError(Exception):
    def __init__(self):
        super().__init__("MiniLM embeddings unavailable. Install dependencies and run PYTHONPATH=backend .venv/bin/python -m app.embeddings --download, then restart.")


def cache_directory():
    return str(Path(os.getenv("MINILM_CACHE_DIR", str(Path(__file__).resolve().parents[2] / "data" / "models"))).resolve())


@lru_cache(maxsize=1)
def model():
    try:
        import torch
        from sentence_transformers import SentenceTransformer
        torch.set_num_threads(2)
        # Resolve an already-downloaded local snapshot: no tokens, HTTP, or remote code.
        from huggingface_hub import snapshot_download
        snapshot = snapshot_download(MODEL_ID, revision=REVISION, cache_dir=cache_directory(), token=False, local_files_only=True, allow_patterns=["*.json","*.safetensors","*.txt"], ignore_patterns=["onnx/*","openvino/*"])
        instance = SentenceTransformer(snapshot, device="cpu", token=False, local_files_only=True, trust_remote_code=False, model_kwargs={"use_safetensors":True})
        if instance.get_embedding_dimension() != DIMENSIONS:
            raise ValueError("Unexpected embedding dimension")
        return instance
    except Exception:
        raise EmbeddingError() from None


def is_current(vector):
    return isinstance(vector, dict) and vector.get("model") == MODEL_ID and vector.get("revision") == REVISION and len(vector.get("values", [])) == DIMENSIONS


def embed_many(texts):
    if not texts:
        return []
    try:
        import numpy as np
        with _lock:
            encoder = model()
            # MiniLM has a 256 word-piece window. Pool normalized window vectors
            # so long chunks/memories are fully encoded instead of silently truncated.
            windows, groups = [], []
            width = encoder.max_seq_length - encoder.tokenizer.num_special_tokens_to_add(pair=False)
            for text in texts:
                ids = encoder.tokenizer.encode(text, add_special_tokens=False, truncation=False)
                begin = len(windows)
                start = 0
                pieces = encoder.tokenizer.convert_ids_to_tokens(ids)
                while start < len(ids) or (not ids and start == 0):
                    end = min(start + width, len(ids))
                    # Prefer whole WordPiece words at each window boundary.
                    while end > start + 1 and end < len(ids) and pieces[end].startswith("##"):
                        end -= 1
                    window = encoder.tokenizer.decode(ids[start:end], skip_special_tokens=False)
                    while len(encoder.tokenizer.encode(window, add_special_tokens=True)) > encoder.max_seq_length and end > start + 1:
                        end -= 1
                        window = encoder.tokenizer.decode(ids[start:end], skip_special_tokens=False)
                    windows.append(window)
                    if not ids:
                        break
                    start = end
                groups.append((begin,len(windows)))
            encoded = encoder.encode(windows, batch_size=32, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
            result = []
            for begin,end in groups:
                vector = encoded[begin:end].mean(axis=0)
                vector = vector / max(float(np.linalg.norm(vector)), 1e-12)
                result.append({"model":MODEL_ID,"revision":REVISION,"values":vector.tolist()})
            return result
    except EmbeddingError:
        raise
    except Exception:
        raise EmbeddingError() from None


def embed(text):
    return embed_many([text])[0]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--download",action="store_true",required=True)
    parser.parse_args()
    from huggingface_hub import snapshot_download
    snapshot_download(MODEL_ID,revision=REVISION,cache_dir=cache_directory(),token=False,allow_patterns=["*.json","*.safetensors","*.txt"],ignore_patterns=["onnx/*","openvino/*"])
    print(f"Downloaded {MODEL_ID} at pinned revision {REVISION} to {cache_directory()}")
