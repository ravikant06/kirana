"""
Our BM25 (kirana_ai/sparse.py) vs fastembed's Qdrant/bm25, side by side. Offline: no Qdrant, no API key.

    python -m eval.compare_sparse show "Opened rice cannot be returned."   # tokens and weights, both ways
    python -m eval.compare_sparse rank "can I return opened rice"          # top chunks of kb/seed, both ways
    python -m eval.compare_sparse eval                                     # recall@k on the golden set
    python -m eval.compare_sparse eval --avg-len 256                       # fastembed with its default avg_len

Sparse only: this measures the BM25 branch alone, not hybrid. Dense would hide much of
the difference, which is the point of looking at the branch by itself.

Scoring is done here, the way Qdrant does it with Modifier.IDF:

    score(q, d) = Σ over query terms t in d:  IDF(t) · w_d(t)
    IDF(t)      = ln(1 + (N − n_t + 0.5) / (n_t + 0.5))

Our documents are encoded one document at a time, as the worker does, so our avg_len
quirk is measured as it is in production.
"""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from fastembed import SparseTextEmbedding
from fastembed.sparse.bm25 import Bm25

from eval.metrics import CaseResult, summarise
from kirana_ai import chunker, config, loader, sparse

GOLDEN = Path(__file__).parent / "golden" / "policy_questions.json"
MODEL = "Qdrant/bm25"


class Ours:
    name = "ours"

    def tokens(self, text: str) -> list[str]:
        return sparse.tokenize(text)

    def token_id(self, token: str) -> int:
        return sparse._index(token)

    def encode_corpus(self, chunks: list[dict]) -> list[dict[int, float]]:
        # Per document, like worker.py: avg_len is that document's average.
        by_doc = defaultdict(list)
        for i, c in enumerate(chunks):
            by_doc[c["doc_id"]].append(i)
        out: list[dict[int, float]] = [{}] * len(chunks)
        for idx in by_doc.values():
            for i, v in zip(idx, sparse.encode_documents([chunks[i]["text"] for i in idx])):
                out[i] = dict(zip(v.indices, v.values))
        return out

    def encode_query(self, text: str) -> dict[int, float]:
        v = sparse.encode_query(text)
        return dict(zip(v.indices, v.values))


class FastEmbed:
    name = "fastembed"

    def __init__(self, avg_len: float):
        self.avg_len = avg_len
        self.model = SparseTextEmbedding(MODEL, avg_len=avg_len)
        self.inner = Bm25(MODEL)    # same pipeline, used only to show the tokens

    def tokens(self, text: str) -> list[str]:
        return self.inner._stem(self.inner.tokenizer.tokenize(text))

    def token_id(self, token: str) -> int:
        return Bm25.compute_token_id(token)

    def encode_corpus(self, chunks: list[dict]) -> list[dict[int, float]]:
        return [dict(zip(e.indices.tolist(), e.values.tolist()))
                for e in self.model.embed([c["text"] for c in chunks])]

    def encode_query(self, text: str) -> dict[int, float]:
        e = next(iter(self.model.query_embed(text)))
        return dict(zip(e.indices.tolist(), e.values.tolist()))


class Index:
    """Encoded chunks plus document frequencies: enough to score like Qdrant."""

    def __init__(self, impl, chunks: list[dict]):
        self.impl, self.chunks = impl, chunks
        self.vectors = impl.encode_corpus(chunks)
        self.df = Counter(i for v in self.vectors for i in v)

    def idf(self, token_id: int) -> float:
        n, total = self.df.get(token_id, 0), len(self.vectors)
        return math.log(1 + (total - n + 0.5) / (n + 0.5))

    def search(self, query: str, k: int) -> list[tuple[float, dict]]:
        q = self.impl.encode_query(query)
        scored = []
        for chunk, vec in zip(self.chunks, self.vectors):
            s = sum(self.idf(t) * qw * vec[t] for t, qw in q.items() if t in vec)
            if s > 0:
                scored.append((s, chunk))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:k]


def load_chunks() -> list[dict]:
    docs = loader.load_documents(config.KB_DIR)
    return chunker.chunk_documents(docs, config.CHUNK_SIZE, config.CHUNK_OVERLAP)


def fastembed_avg_len(chunks: list[dict], requested: float | None) -> float:
    if requested:
        return requested
    probe = Bm25(MODEL)
    lengths = [len(probe._stem(probe.tokenizer.tokenize(c["text"]))) for c in chunks]
    return sum(lengths) / len(lengths)


def cmd_show(text: str, impls) -> None:
    print(f"text: {text!r}\n")
    for impl in impls:
        tokens = impl.tokens(text)
        print(f"── {impl.name}: {len(tokens)} tokens, {len(set(tokens))} distinct")
        print(f"   tokens: {tokens}")
        # Weights for this text alone (a one-text corpus, so length norm is neutral for ours).
        vec = impl.encode_corpus([{"doc_id": "x", "text": text}])[0]
        for token in dict.fromkeys(tokens):
            tid = impl.token_id(token)
            print(f"   {token:<18} id={tid:<11} tf-weight={vec.get(tid, 0):.3f}")
        print()


def cmd_rank(query: str, impls, chunks, k: int) -> None:
    print(f"query: {query!r}\n")
    for impl in impls:
        print(f"── {impl.name}: query tokens {impl.tokens(query)}")
        index = Index(impl, chunks)
        for rank, (score, c) in enumerate(index.search(query, k), 1):
            preview = " ".join(c["text"].split())[:90]
            print(f"   {rank}. {score:6.2f}  {c['chunk_id']:<28} {preview}")
        print()


def cmd_eval(impls, chunks, depth: int) -> None:
    cases = json.loads(GOLDEN.read_text())["cases"]
    ranks: dict[str, dict[str, int | None]] = {}
    for impl in impls:
        index = Index(impl, chunks)
        results = []
        for case in cases:
            gold = case["gold_substring"].lower()
            hits = index.search(case["query"], depth)
            rank = next((r for r, (_, c) in enumerate(hits, 1) if gold in c["text"].lower()), None)
            results.append(CaseResult(case_id=case["id"], query=case["query"], rank=rank))
            ranks.setdefault(case["id"], {"query": case["query"]})[impl.name] = rank
        s = summarise(results)
        print(f"{impl.name:<10} n={s['n']}  recall@1={s['recall@1']:.2f}  recall@4={s['recall@4']:.2f}  "
              f"recall@10={s['recall@10']:.2f}  MRR={s['mrr']:.3f}   "
              f"(recall@4 95% CI {s['recall@4_ci95'][0]:.2f}–{s['recall@4_ci95'][1]:.2f})")

    names = [i.name for i in impls]
    diff = [(cid, r) for cid, r in ranks.items() if r[names[0]] != r[names[1]]]
    print(f"\nCases where the rank differs ({len(diff)}; '-' = not in top {depth}):")
    for cid, r in diff:
        cells = "  ".join(f"{n}={r[n] or '-':<3}" for n in names)
        print(f"   {cid}  {cells}  {r['query']}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["show", "rank", "eval"])
    p.add_argument("text", nargs="?", help="text for show, query for rank")
    p.add_argument("-k", type=int, default=5, help="rank: how many chunks to show")
    p.add_argument("--avg-len", type=float, help="fastembed's avg_len (default: measured on kb/seed)")
    args = p.parse_args()
    if args.command in {"show", "rank"} and not args.text:
        p.error(f"{args.command} needs a text")

    chunks = load_chunks()
    avg_len = fastembed_avg_len(chunks, args.avg_len)
    print(f"kb/seed: {len(chunks)} chunks; fastembed avg_len = {avg_len:.1f}\n")
    impls = [Ours(), FastEmbed(avg_len)]

    if args.command == "show":
        cmd_show(args.text, impls)
    elif args.command == "rank":
        cmd_rank(args.text, impls, chunks, args.k)
    else:
        cmd_eval(impls, chunks, depth=10)


if __name__ == "__main__":
    main()
