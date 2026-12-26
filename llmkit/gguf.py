"""Minimal GGUF metadata reader (stdlib only). Reads the header key/values, skips big arrays."""
import os
import struct

_SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


class _R:
    def __init__(self, f):
        self.f = f

    def take(self, fmt):
        n = struct.calcsize(fmt)
        return struct.unpack(fmt, self.f.read(n))[0]

    def string(self):
        n = self.take("<Q")
        return self.f.read(n).decode("utf-8", "replace")

    def value(self, t, keep_array):
        if t in _SCALAR:
            return self.take(_SCALAR[t])
        if t == 8:
            return self.string()
        if t == 9:
            et = self.take("<I")
            n = self.take("<Q")
            if not keep_array and et in _SCALAR:  # skip e.g. tokenizer vocab fast
                self.f.seek(n * struct.calcsize(_SCALAR[et]), 1)
                return f"<array {n}>"
            if not keep_array and et == 8:
                for _ in range(n):
                    self.f.seek(self.take("<Q"), 1)
                return f"<array {n}>"
            return [self.value(et, keep_array) for _ in range(n)]
        raise ValueError(f"bad gguf type {t}")


def read_meta(path):
    """Return dict of metadata. Small arrays (<=512 items) are kept (per-layer values)."""
    meta = {}
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        r = _R(f)
        version = r.take("<I")
        r.take("<Q")  # tensor count
        nkv = r.take("<Q")
        for _ in range(nkv):
            key = r.string()
            t = r.take("<I")
            if t == 9:
                pos = f.tell()
                et = r.take("<I")
                n = r.take("<Q")
                f.seek(pos)
                meta[key] = r.value(t, keep_array=(n <= 512 and et != 8))
            else:
                meta[key] = r.value(t, keep_array=False)
    meta["_version"] = version
    meta["_size"] = os.path.getsize(path)
    return meta


def summarize(path):
    """Facts the launcher needs, derived from metadata."""
    m = read_meta(path)
    arch = m.get("general.architecture", "?")

    def g(k, d=None):
        return m.get(f"{arch}.{k}", d)

    layers = int(g("block_count", 0) or 0)
    experts = int(g("expert_count", 0) or 0)
    heads = g("attention.head_count", 0)
    kvh = g("attention.head_count_kv", heads)
    emb = int(g("embedding_length", 0) or 0)
    if isinstance(heads, list):
        heads = max(heads) if heads else 0
    hd_k = g("attention.key_length") or (emb // heads if heads else 128)
    hd_v = g("attention.value_length") or hd_k
    # layers that keep a FULL-length KV cache (sliding-window layers only keep `swa` tokens)
    swa = g("attention.sliding_window")
    pattern = g("attention.sliding_window_pattern")
    swa_fixed = 0  # bytes per slot for sliding-window layers (independent of ctx)
    if isinstance(pattern, list) and swa:
        kv_list = kvh if isinstance(kvh, list) else [kvh] * len(pattern)
        hk_s = g("attention.key_length_swa") or hd_k
        hv_s = g("attention.value_length_swa") or hd_v
        full = [i for i, is_swa in enumerate(pattern) if not is_swa]
        attn_layers = len(full)
        kv_bytes_tok_f16 = sum(kv_list[i] * (hd_k + hd_v) * 2 for i in full)
        swa_fixed = sum(kv_list[i] * (hk_s + hv_s) * 2 * swa for i, s in enumerate(pattern) if s)
    else:
        if isinstance(kvh, list):
            attn_layers = sum(1 for x in kvh if x)
            kvh_n = max(kvh) if kvh else 0
        else:
            kvh_n = int(kvh or 0)
            interval = g("full_attention_interval")
            attn_layers = layers // int(interval) if interval else layers
        kv_bytes_tok_f16 = attn_layers * kvh_n * (hd_k + hd_v) * 2
    name = m.get("general.name") or os.path.basename(path)
    return {
        "file": os.path.basename(path),
        "name": name,
        "arch": arch,
        "size_gb": round(m["_size"] / 1e9, 2),
        "layers": layers,
        "experts": experts,
        "experts_used": int(g("expert_used_count", 0) or 0),
        "moe": experts > 1,
        "native_ctx": int(g("context_length", 0) or 0),
        "attn_layers": attn_layers,
        "sliding_window": swa,
        "kv_kb_per_token_f16": round(kv_bytes_tok_f16 / 1024, 1),
        "swa_mb_per_slot": round(swa_fixed / 1048576),
        "has_template": "tokenizer.chat_template" in m,
        "file_type": m.get("general.file_type"),
        "size_label": m.get("general.size_label"),
    }


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        try:
            print(json.dumps(summarize(p)))
        except Exception as e:  # noqa: BLE001
            print(p, "ERR", e)
