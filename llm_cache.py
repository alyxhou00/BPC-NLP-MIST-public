import hashlib
import json
import pathlib


class LLMCache:
    def __init__(self, cache_dir: pathlib.Path):
        self.cache_dir = cache_dir

    def key(self, payload: dict) -> str:
        data = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(data.encode()).hexdigest()

    def load(self, key: str) -> dict | None:
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return None

    def save(self, key: str, data: dict) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def delete(self, key: str) -> bool:
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            path.unlink()
            return True
        return False
